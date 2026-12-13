"""Photomosaic matching engine (spec section 10). Independent of any API/UI.

cost(t, c) = w_luminance * |mean_t - mean_c|
           + w_layout    * mean |layout_t - layout_c|        (sub-cell shape, 4x3 blocks)
           + w_contrast  * |contrast_t - contrast_c|
           + w_texture   * |texture_t - texture_c|
           + w_edges     * |edges_t - edges_c|
           + w_histogram * 0.5 * L1(hist_t, hist_c)
           + w_colour    * mean |rgb_t - rgb_c|              (optional colour mode)
           + w_water     * brightness_c * water_ratio_t        (no water in light cells)
           + w_cloud     * (1 - valid_pixel_ratio_t)
           + w_reuse     * log1p(prior uses of t)           (multi-frame)
           - w_temporal  * [t was in this cell last frame]  (multi-frame stability)

Every distance term is in [0, 1]; lower cost is better. Stage A (optional) retrieves the top-K tiles
per cell (stable sort, so ties break by tile order = tile id). Stage B solves a global
assignment (SciPy linear_sum_assignment) over the whole library, or over the union of the
top-K candidates when K is set, so a tile is used at most once per frame by default. There is no randomness, so the same inputs always give the same assignment.

match-v2 adds, without changing default results:
- exact column pruning before the assignment: with n cells, a cell's optimal tile is always among
  its n cheapest (otherwise one of those n is free and swapping to it is cheaper), so solving over
  the union of every cell's n cheapest tiles gives the same optimum, faster;
- ``unique_by="location"``: at most one tile per ground location per frame, so rotations or zooms
  of the same place never appear twice. Exact: each location is scored by its cheapest variant;
- exclusions, used by the animation matcher to re-match only cells whose target changed.

match-v3 (2026-12-09) changes the defaults for flat, two-tone targets such as Bad Apple!!:
- target white maps to the library's 80th luma percentile (was 98th), so light cells take
  mid-bright built-up ground (housing estates, roofs) instead of the scarce reclaimed sand;
- contrast, texture, edge and histogram weights are 0. A flat target cell has no texture, so these
  terms penalised busy (urban) tiles and favoured smooth sand and forest;
- the water term keeps water tiles out of light cells (turbid water is as bright as housing);
- the spread penalty: each candidate tile costs ``w_spread`` per already-chosen tile within
  ``spread_radius_m`` of it, plus ``w_spread`` per chosen tile of the same place (another
  rotation, zoom or date). It is not linear, so it is solved by a few rounds of re-assignment
  against the average crowding of the earlier rounds (deterministic).
"""

from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial import cKDTree

from . import features as F

ALGORITHM_VERSION = "match-v3"


SPREAD_DEFAULT = 0.002  # measured on real frames; see docs/poc-report.md section 7


@dataclass(frozen=True)
class MatchWeights:
    luminance: float = 1.0
    layout: float = 0.75
    contrast: float = 0.0
    texture: float = 0.0
    edges: float = 0.0
    histogram: float = 0.0
    colour: float = 0.0
    water: float = 0.3
    spread: float = SPREAD_DEFAULT
    cloud: float = 1.0
    reuse: float = 0.0
    temporal: float = 0.0


@dataclass(frozen=True)
class MatchConfig:
    weights: MatchWeights = field(default_factory=MatchWeights)
    # None = assign over the whole library (measured best; see docs/poc-report.md). An int
    # restricts the global assignment to the union of each cell's top-K tiles (for big libraries).
    candidates_per_cell: int | None = None
    duplicates: str = "forbid"  # "forbid": unique per frame (global assignment); "allow": greedy
    # "tile": each tile at most once per frame; "location": each ground location at most once
    # (all zoom/rotation/date variants of one place count as one). See Library.location_groups.
    unique_by: str = "tile"
    luminance_mapping: str = "library"  # "library": map target 0..1 onto library range; "none"
    mapping_percentiles: tuple[float, float] = (2.0, 80.0)
    spread_radius_m: float = 1500.0
    spread_rounds: int = 3
    # a chosen tile of the *same place* (another rotation/zoom/date) counts this many neighbours
    spread_same_place: float = 10.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["algorithm_version"] = ALGORITHM_VERSION
        d["feature_version"] = F.FEATURE_VERSION
        d["random_seed"] = None  # the baseline uses no randomness
        return d


@dataclass
class TileContext:
    """Per-tile facts the place-aware terms need. Built by ``Library.context()``."""

    water: np.ndarray  # (T,) water share 0..1
    centres: np.ndarray  # (T, 2) footprint centre, SVY21 metres
    groups: np.ndarray  # (T,) ground-location id (all variants of one place share it)
    areas: np.ndarray  # (T,) planning-area id (first intersecting area)
    _tree: cKDTree | None = None

    @property
    def tree(self) -> cKDTree:
        if self._tree is None:
            self._tree = cKDTree(self.centres)
        return self._tree


class InsufficientTilesError(ValueError):
    pass


def luminance_range(lib_features: np.ndarray, pct: tuple[float, float]) -> tuple[float, float]:
    lo, hi = np.percentile(lib_features[:, F.SL_MEAN], pct)
    return float(lo), float(hi)


def map_luminance(patches: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Map target luma 0..1 linearly onto the library's achievable range [lo, hi]."""
    return lo + np.asarray(patches, np.float32) * (hi - lo)


def _distance(a: np.ndarray, b: np.ndarray, w: MatchWeights) -> np.ndarray:
    """Weighted feature distance; ``a`` and ``b`` broadcast against each other (..., F)."""
    cost = w.luminance * np.abs(a[..., F.SL_MEAN] - b[..., F.SL_MEAN])
    for wt, sl in ((w.contrast, F.SL_CONTRAST), (w.texture, F.SL_TEXTURE), (w.edges, F.SL_EDGE)):
        if wt:
            cost += wt * np.abs(a[..., sl] - b[..., sl])
    if w.layout:
        cost += w.layout * np.abs(a[..., F.SL_LAYOUT] - b[..., F.SL_LAYOUT]).mean(axis=-1)
    if w.histogram:
        cost += w.histogram * 0.5 * np.abs(a[..., F.SL_HIST] - b[..., F.SL_HIST]).sum(axis=-1)
    return cost


CHUNK = 64


def cost_matrix(
    target: np.ndarray,
    tiles: np.ndarray,
    w: MatchWeights,
    *,
    tile_penalty: np.ndarray | None = None,
    target_rgb: np.ndarray | None = None,
    tile_rgb: np.ndarray | None = None,
    workers: int | None = None,
) -> np.ndarray:
    """(C, F) target features x (T, F) tile features -> (C, T) float64 cost.

    Computed in chunks of cells so the (chunk, T, 12) layout intermediate stays small. Chunks run
    on threads (NumPy releases the GIL); results do not depend on the number of workers.
    """
    a_all, b = target.astype(np.float32), tiles.astype(np.float32)[None, :, :]
    out = np.empty((a_all.shape[0], b.shape[1]), dtype=np.float64)

    def run(i: int) -> None:
        a = a_all[i : i + CHUNK, None, :]
        c = _distance(a, b, w)
        if w.colour and target_rgb is not None and tile_rgb is not None:
            c += w.colour * np.abs(target_rgb[i : i + CHUNK, None, :] - tile_rgb[None, :, :]).mean(
                axis=2
            )
        out[i : i + CHUNK] = c

    starts = range(0, a_all.shape[0], CHUNK)
    n = workers or min(8, os.cpu_count() or 1)
    if n > 1 and len(starts) > 1:
        with ThreadPoolExecutor(n) as ex:
            list(ex.map(run, starts))
    else:
        for i in starts:
            run(i)
    if tile_penalty is not None:
        out += tile_penalty[None, :]
    return out


def pair_cost(target: np.ndarray, tiles: np.ndarray, w: MatchWeights) -> np.ndarray:
    """Feature cost of row i of ``target`` against row i of ``tiles`` (no penalties)."""
    return _distance(target.astype(np.float32), tiles.astype(np.float32), w).astype(np.float64)


def brightness(target: np.ndarray, lum_range: tuple[float, float] | None) -> np.ndarray:
    """Target cell brightness 0..1 (before luminance mapping) from mapped features."""
    mean = target[:, F.SL_MEAN].astype(np.float64)
    if lum_range is None:
        return np.clip(mean, 0, 1)
    lo, hi = lum_range
    return np.clip((mean - lo) / max(hi - lo, 1e-9), 0, 1)


def water_cost(bright: np.ndarray, ctx: TileContext | None, w: MatchWeights) -> np.ndarray | None:
    """(C, T) water-in-light-cell term, or None when off."""
    if not w.water or ctx is None:
        return None
    return w.water * bright[:, None] * ctx.water[None, :]


def crowding(
    chosen: np.ndarray, ctx: TileContext, radius: float, same_place: float = 1.0
) -> np.ndarray:
    """Per tile: chosen tiles within ``radius`` plus ``same_place`` x chosen tiles of its place."""
    if len(chosen) == 0:
        return np.zeros(len(ctx.groups))
    near = cKDTree(ctx.centres[chosen]).query_ball_point(ctx.centres, r=radius, return_length=True)
    same = np.bincount(ctx.groups[chosen], minlength=int(ctx.groups.max()) + 1)[ctx.groups]
    return near.astype(np.float64) + same_place * same


def _self_crowding(
    own: np.ndarray, ctx: TileContext, radius: float, same_place: float = 1.0
) -> np.ndarray:
    """(C, T) each row's own tile's contribution to ``crowding`` (to subtract it)."""
    out = np.zeros((len(own), len(ctx.groups)))
    near = ctx.tree.query_ball_point(ctx.centres[own], r=radius)
    for c, cols in enumerate(near):
        out[c, cols] += 1.0
    out += same_place * (ctx.groups[None, :] == ctx.groups[own][:, None])
    return out


def spread_solve(
    cost: np.ndarray,
    cfg: MatchConfig,
    ctx: TileContext | None,
    *,
    fixed: np.ndarray | None = None,
    excluded: np.ndarray | None = None,
) -> np.ndarray:
    """``solve`` plus the spread penalty (when ``weights.spread`` > 0 and ``ctx`` is given).

    ``fixed`` are tiles already placed in this frame by cells that are not being solved; they
    crowd their neighbourhood in every round. Each round re-solves against the average crowding of
    all earlier rounds (fictitious play), which damps oscillation. The round with the lowest true
    objective (cost + spread penalty of the actual assignment) is returned, so spreading never
    does worse on that objective than plain matching. Deterministic.
    """
    groups = ctx.groups if ctx is not None else None
    idx = solve(cost, cfg, groups=groups, excluded=excluded)
    w, r, sp = cfg.weights.spread, cfg.spread_radius_m, cfg.spread_same_place
    if not w or ctx is None or cfg.spread_rounds < 1:
        return idx
    base = crowding(fixed, ctx, r, sp) if fixed is not None and len(fixed) else 0.0
    rows = np.arange(cost.shape[0])

    def objective(assignment: np.ndarray) -> float:
        crowd = crowding(assignment, ctx, r, sp) + base
        own = 1.0 + sp  # each chosen tile counts itself once as a neighbour and once as its place
        return float(cost[rows, assignment].sum() + w * (crowd[assignment] - own).sum())

    best, best_j = idx, objective(idx)
    crowd_sum = np.zeros(cost.shape[1])
    self_sum = np.zeros_like(cost)
    for k in range(1, cfg.spread_rounds + 1):
        crowd_sum += crowding(idx, ctx, r, sp)
        self_sum += _self_crowding(idx, ctx, r, sp)
        pen = base + (crowd_sum[None, :] - self_sum) / k
        idx = solve(cost + w * pen, cfg, groups=groups, excluded=excluded)
        j = objective(idx)
        if j < best_j:
            best, best_j = idx, j
    return best


def spread_metrics(idx: np.ndarray, ctx: TileContext, radius: float) -> dict:
    """How concentrated a frame's places are. Lower neighbours and repeats = more spread."""
    groups = ctx.groups[idx]
    counts = np.bincount(groups)
    near = cKDTree(ctx.centres[idx]).query_ball_point(
        ctx.centres[idx], r=radius, return_length=True
    )
    return {
        "repeated_place_cells": int((counts[groups] > 1).sum()),
        "mean_neighbours_within_radius": float(np.mean(near - 1)),
        "planning_areas_used": int(len(np.unique(ctx.areas[idx]))),
    }


def retrieve_candidates(cost: np.ndarray, k: int) -> np.ndarray:
    """Top-k tile indices per cell, best first; ties break by tile index (deterministic)."""
    k = min(k, cost.shape[1])
    return np.argsort(cost, axis=1, kind="stable")[:, :k]


def assign(
    cost: np.ndarray, candidates: np.ndarray | None = None, duplicates: str = "forbid"
) -> np.ndarray:
    """Tile index per cell.

    ``forbid``: optimal unique assignment (Hungarian / LSA) over the whole library, or over the
    union of ``candidates`` when given. ``allow``: each cell's best tile (ties -> lowest index).
    """
    n_cells, n_tiles = cost.shape
    if duplicates == "allow":
        if candidates is None:
            return np.argmin(cost, axis=1)  # argmin returns the first (lowest index) minimum
        return candidates[:, 0].copy()
    if duplicates != "forbid":
        raise ValueError(f"unknown duplicates policy {duplicates!r}")
    if n_tiles < n_cells:
        raise InsufficientTilesError(
            f"{n_tiles} tiles cannot fill {n_cells} cells without repeats; "
            "use a smaller grid, a larger library, or duplicates='allow'"
        )
    if candidates is None:
        return _lsa(cost)
    union = np.unique(candidates.ravel())
    if union.size < n_cells:  # tiny libraries / tiny k: top up with globally best columns
        in_union = set(union.tolist())
        extra = [i for i in np.argsort(cost.min(axis=0), kind="stable") if i not in in_union]
        union = np.sort(np.concatenate([union, extra[: n_cells - union.size]])).astype(int)
    rows, cols = linear_sum_assignment(cost[:, union])
    out = np.empty(n_cells, dtype=int)
    out[rows] = union[cols]
    return out


def _lsa(cost: np.ndarray) -> np.ndarray:
    """Optimal unique assignment, pruned exactly to the union of each row's n cheapest columns."""
    n_rows, n_cols = cost.shape
    cols = np.arange(n_cols)
    if n_cols > 2 * n_rows:
        cols = np.unique(np.argpartition(cost, n_rows - 1, axis=1)[:, :n_rows])
    rows, chosen = linear_sum_assignment(cost[:, cols])
    out = np.empty(n_rows, dtype=int)
    out[rows] = cols[chosen]
    return out


def group_reduce(cost: np.ndarray, groups: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-group minimum. Returns (C, G) cost and the (C, G) tile index achieving it.

    ``groups`` gives each tile's group id in 0..G-1. Ties pick the lowest tile index.
    """
    order = np.argsort(groups, kind="stable")
    g_sorted = groups[order]
    starts = np.flatnonzero(np.r_[True, g_sorted[1:] != g_sorted[:-1]])
    cs = cost[:, order]
    gmin = np.minimum.reduceat(cs, starts, axis=1)
    sizes = np.diff(np.r_[starts, len(order)])
    pos = np.where(cs == np.repeat(gmin, sizes, axis=1), np.arange(len(order)), len(order))
    first = np.minimum.reduceat(pos, starts, axis=1)
    return gmin, order[first]


def solve(
    cost: np.ndarray,
    cfg: MatchConfig,
    *,
    groups: np.ndarray | None = None,
    excluded: np.ndarray | None = None,
) -> np.ndarray:
    """Tile index per row of ``cost`` under ``cfg``'s uniqueness policy.

    ``excluded`` (bool per tile) removes tiles, e.g. those held by unchanged cells. With
    ``unique_by="location"`` pass ``groups`` (Library.location_groups) and exclude whole groups.
    """
    allowed = np.arange(cost.shape[1]) if excluded is None else np.flatnonzero(~excluded)
    sub = cost[:, allowed]
    if cfg.unique_by == "location" and cfg.duplicates == "forbid":
        if groups is None:
            raise ValueError("unique_by='location' needs the library's location groups")
        g_ids, g_local = np.unique(groups[allowed], return_inverse=True)
        gcost, gbest = group_reduce(sub, g_local)
        cand = None
        if cfg.candidates_per_cell:
            cand = retrieve_candidates(gcost, cfg.candidates_per_cell)
        chosen_group = assign(gcost, cand, "forbid")
        return allowed[gbest[np.arange(len(chosen_group)), chosen_group]]
    if cfg.unique_by not in ("tile", "location"):
        raise ValueError(f"unknown unique_by {cfg.unique_by!r}")
    cand = None
    if cfg.candidates_per_cell:
        cand = retrieve_candidates(sub, cfg.candidates_per_cell)
    return allowed[assign(sub, cand, cfg.duplicates)]


def assign_greedy_unique(cost: np.ndarray) -> np.ndarray:
    """Baseline for benchmarking: cells in raster order take their best unused tile."""
    used: set[int] = set()
    out = np.empty(cost.shape[0], dtype=int)
    order = np.argsort(cost, axis=1, kind="stable")
    for c in range(cost.shape[0]):
        out[c] = next(int(t) for t in order[c] if int(t) not in used)
        used.add(int(out[c]))
    return out


@dataclass
class FrameMatch:
    tile_idx: np.ndarray  # (C,) library index per cell, row-major
    cost: np.ndarray  # (C,) raw weighted cost of the chosen tile
    target_features: np.ndarray  # (C, F) after luminance mapping
    metrics: dict

    def assignment_hash(self, ids: list[str]) -> str:
        return hashlib.sha256(",".join(ids[i] for i in self.tile_idx).encode()).hexdigest()


def tile_quality_penalty(tiles: list[dict], w: MatchWeights) -> np.ndarray:
    return w.cloud * (1.0 - np.array([t["valid_pixel_ratio"] for t in tiles], dtype=np.float64))


def match_frame(
    target_patches: np.ndarray,
    lib_features: np.ndarray,
    cfg: MatchConfig,
    *,
    lum_range: tuple[float, float] | None = None,
    base_penalty: np.ndarray | None = None,
    usage: np.ndarray | None = None,
    previous: np.ndarray | None = None,
    ctx: TileContext | None = None,
) -> FrameMatch:
    """Match one frame's cell patches (C, h, w; luma 0..1) against the library."""
    w = cfg.weights
    patches = target_patches
    mapped = None
    if cfg.luminance_mapping == "library":
        lo, hi = lum_range or luminance_range(lib_features, cfg.mapping_percentiles)
        patches = map_luminance(patches, lo, hi)
        mapped = (lo, hi)
    tf = F.features_from_patches(patches)
    penalty = np.zeros(lib_features.shape[0]) if base_penalty is None else base_penalty.copy()
    if usage is not None and w.reuse:
        penalty += w.reuse * np.log1p(usage)
    cost = cost_matrix(tf, lib_features, w, tile_penalty=penalty)
    if previous is not None and w.temporal:
        cost[np.arange(cost.shape[0]), previous] -= w.temporal
    wc = water_cost(brightness(tf, mapped), ctx, w)
    if wc is not None:
        cost += wc
    idx = spread_solve(cost, cfg, ctx)
    chosen = cost[np.arange(len(idx)), idx]
    metrics = frame_metrics(tf, lib_features[idx], chosen)
    if ctx is not None:
        metrics |= spread_metrics(idx, ctx, cfg.spread_radius_m)
    return FrameMatch(idx, chosen, tf, metrics)


def _corr(x: np.ndarray, y: np.ndarray) -> float | None:
    if x.std() < 1e-6 or y.std() < 1e-6:  # flat (e.g. an all-black frame): undefined
        return None
    r = float(np.corrcoef(x, y)[0, 1])
    return r if np.isfinite(r) else None


def frame_metrics(target: np.ndarray, chosen: np.ndarray, cost: np.ndarray) -> dict:
    """Frame-level measured metrics. None of these is a 'percentage match'."""
    lum_err = np.abs(target[:, F.SL_MEAN] - chosen[:, F.SL_MEAN])
    return {
        "mean_cost": float(cost.mean()),
        "max_cost": float(cost.max()),
        "mean_abs_luminance_error": float(lum_err.mean()),
        "cell_luminance_correlation": _corr(target[:, F.SL_MEAN], chosen[:, F.SL_MEAN]),
        "layout_correlation": _corr(target[:, F.SL_LAYOUT].ravel(), chosen[:, F.SL_LAYOUT].ravel()),
    }


METRIC_DOCS = {
    "mean_cost": "mean raw weighted cost of chosen tiles (lower is better; unitless)",
    "mean_abs_luminance_error": "mean |target - tile| luma per cell after mapping (0..1 scale)",
    "cell_luminance_correlation": "Pearson r between target and tile mean luma across cells",
    "layout_correlation": "Pearson r between target and tile 4x3 block luma across all cells "
    "(how well sub-cell shape is reproduced); None when the target is flat",
}
