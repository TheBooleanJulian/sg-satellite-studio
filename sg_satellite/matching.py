"""Photomosaic matching engine (spec section 10). Independent of any API/UI.

cost(t, c) = w_luminance * |mean_t - mean_c|
           + w_layout    * mean |layout_t - layout_c|        (sub-cell shape, 4x3 blocks)
           + w_contrast  * |contrast_t - contrast_c|
           + w_texture   * |texture_t - texture_c|
           + w_edges     * |edges_t - edges_c|
           + w_histogram * 0.5 * L1(hist_t, hist_c)
           + w_colour    * mean |rgb_t - rgb_c|              (optional colour mode)
           + w_cloud     * (1 - valid_pixel_ratio_t)
           + w_reuse     * log1p(prior uses of t)           (multi-frame)
           - w_temporal  * [t was in this cell last frame]  (multi-frame stability)

Every distance term is in [0, 1]; lower cost is better. Stage A (optional) retrieves the top-K tiles
per cell (stable sort, so ties break by tile order = tile id). Stage B solves a global
assignment (SciPy linear_sum_assignment) over the whole library, or over the union of the
top-K candidates when K is set, so a tile is used at most once per frame by default. There is no randomness, so the same inputs always give the same assignment.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import features as F

ALGORITHM_VERSION = "match-v1"


@dataclass(frozen=True)
class MatchWeights:
    luminance: float = 1.0
    layout: float = 0.75
    contrast: float = 0.2
    texture: float = 0.05
    edges: float = 0.05
    histogram: float = 0.1
    colour: float = 0.0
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
    luminance_mapping: str = "library"  # "library": map target 0..1 onto library range; "none"
    mapping_percentiles: tuple[float, float] = (2.0, 98.0)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["algorithm_version"] = ALGORITHM_VERSION
        d["feature_version"] = F.FEATURE_VERSION
        d["random_seed"] = None  # the baseline uses no randomness
        return d


class InsufficientTilesError(ValueError):
    pass


def luminance_range(lib_features: np.ndarray, pct: tuple[float, float]) -> tuple[float, float]:
    lo, hi = np.percentile(lib_features[:, F.SL_MEAN], pct)
    return float(lo), float(hi)


def map_luminance(patches: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Map target luma 0..1 linearly onto the library's achievable range [lo, hi]."""
    return lo + np.asarray(patches, np.float32) * (hi - lo)


def cost_matrix(
    target: np.ndarray,
    tiles: np.ndarray,
    w: MatchWeights,
    *,
    tile_penalty: np.ndarray | None = None,
    target_rgb: np.ndarray | None = None,
    tile_rgb: np.ndarray | None = None,
) -> np.ndarray:
    """(C, F) target features x (T, F) tile features -> (C, T) float64 cost.

    Computed in chunks of cells so the (chunk, T, 12) layout intermediate stays small.
    """
    chunk = 128
    if target.shape[0] > chunk:
        parts = [
            cost_matrix(
                target[i : i + chunk],
                tiles,
                w,
                tile_penalty=tile_penalty,
                target_rgb=None if target_rgb is None else target_rgb[i : i + chunk],
                tile_rgb=tile_rgb,
            )
            for i in range(0, target.shape[0], chunk)
        ]
        return np.vstack(parts)
    a, b = target.astype(np.float32), tiles.astype(np.float32)
    cost = w.luminance * np.abs(a[:, None, F.SL_MEAN] - b[None, :, F.SL_MEAN])
    for wt, sl in ((w.contrast, F.SL_CONTRAST), (w.texture, F.SL_TEXTURE), (w.edges, F.SL_EDGE)):
        if wt:
            cost += wt * np.abs(a[:, None, sl] - b[None, :, sl])
    if w.layout:
        cost += w.layout * np.abs(a[:, None, F.SL_LAYOUT] - b[None, :, F.SL_LAYOUT]).mean(axis=2)
    if w.histogram:
        cost += (
            w.histogram * 0.5 * np.abs(a[:, None, F.SL_HIST] - b[None, :, F.SL_HIST]).sum(axis=2)
        )
    if w.colour and target_rgb is not None and tile_rgb is not None:
        cost += w.colour * np.abs(target_rgb[:, None, :] - tile_rgb[None, :, :]).mean(axis=2)
    cost = cost.astype(np.float64)
    if tile_penalty is not None:
        cost += tile_penalty[None, :]
    return cost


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
        rows, cols = linear_sum_assignment(cost)
        out = np.empty(n_cells, dtype=int)
        out[rows] = cols
        return out
    union = np.unique(candidates.ravel())
    if union.size < n_cells:  # tiny libraries / tiny k: top up with globally best columns
        in_union = set(union.tolist())
        extra = [i for i in np.argsort(cost.min(axis=0), kind="stable") if i not in in_union]
        union = np.sort(np.concatenate([union, extra[: n_cells - union.size]])).astype(int)
    rows, cols = linear_sum_assignment(cost[:, union])
    out = np.empty(n_cells, dtype=int)
    out[rows] = union[cols]
    return out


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
) -> FrameMatch:
    """Match one frame's cell patches (C, h, w; luma 0..1) against the library."""
    w = cfg.weights
    patches = target_patches
    if cfg.luminance_mapping == "library":
        lo, hi = lum_range or luminance_range(lib_features, cfg.mapping_percentiles)
        patches = map_luminance(patches, lo, hi)
    tf = F.features_from_patches(patches)
    penalty = np.zeros(lib_features.shape[0]) if base_penalty is None else base_penalty.copy()
    if usage is not None and w.reuse:
        penalty += w.reuse * np.log1p(usage)
    cost = cost_matrix(tf, lib_features, w, tile_penalty=penalty)
    if previous is not None and w.temporal:
        cost[np.arange(cost.shape[0]), previous] -= w.temporal
    cand = None
    if cfg.candidates_per_cell:
        cand = retrieve_candidates(cost, cfg.candidates_per_cell)
    idx = assign(cost, cand, cfg.duplicates)
    chosen = cost[np.arange(len(idx)), idx]
    metrics = frame_metrics(tf, lib_features[idx], chosen)
    return FrameMatch(idx, chosen, tf, metrics)


def _corr(x: np.ndarray, y: np.ndarray) -> float | None:
    if x.std() < 1e-9 or y.std() < 1e-9:
        return None
    return float(np.corrcoef(x, y)[0, 1])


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
