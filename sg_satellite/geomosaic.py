"""Land-cover geomosaic (geo-v1): animation silhouettes drawn with real Singapore edges.

The engine matches *geography*, not brightness. Each frame's black areas are filled with
vegetation and its white areas with built-up land, using whole windows of untouched Sentinel-2
imagery whose own land-cover boundary follows the silhouette's edge.

1. Frame extraction: each source frame becomes a white-share map, a binary mask, an edge map and
   its two dominant colours, on a canvas that keeps the source aspect (4:3 for Bad Apple!!).
2. Land cover: the Sentinel-2 Scene Classification Layer (20 m) is reprojected onto the prepared
   10 m SVY21 grid. urban = SCL 5 minus bright smooth bare ground, vegetation = SCL 4,
   water = SCL 6, split into dark water (as dark and green as vegetation: reads as black) and
   bright water (blue or pale: reads as neither), bare = bright smooth SCL 5 (sand, reclaimed land).
3. Candidate windows: every clean position x rotation x zoom-out of every scene is described by
   smoothed urban and "neither" shares on a small point grid, cached under ``data/``.
4. Layout: an adaptive quadtree over grids (by default 1, 2, 4, 8 and 16 cells per side). A
   cell splits into four only where the smaller windows fit the target clearly better
   (``margin``), with hysteresis over time, so a uniform frame stays one or a few big windows.
5. Assignment: greedy over each cell's best windows; windows may not overlap on the ground. A seam
   pass then re-picks among each cell's best windows to continue the neighbours' land cover across
   shared borders and to prefer the neighbours' acquisition date.
6. Render: windows are resampled from the imagery as they are. No tone change, no overlay.

Cost per descriptor point, with t the target white share, u urban and
o = 0.2 dark water + bright water + bare: ``(1 - t)(u + o) + t(1 - u)``, weighted up to 3x near
the silhouette's edges.

Motion (``GeoConfig.motion``):

- ``sticky``: a cell keeps its window until its target changed by more than ``sticky`` (mean
  absolute change of the white share) since the window was chosen.
- ``hop`` (video default): every cell takes a new window every frame (never last frame's;
  ``hop_repeat`` more for one from its last ``hop_memory`` frames), preferring (``hop_bonus``)
  a window a neighbouring cell showed last frame, if it fits nearly as well
  (``hop_tolerance``), and (``look_weight``) one that looks like the window it replaces
  (mean colour). Still areas reshuffle similar views instead of flashing all-new ones; when
  good windows run short, land cover wins over variety.
- ``fresh``: every frame takes new windows everywhere, none near the previous frame's ground.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import (
    binary_dilation,
    binary_opening,
    distance_transform_edt,
    gaussian_filter,
    map_coordinates,
    uniform_filter,
)

from . import config
from . import features as F
from .composition import fit_to_canvas
from .ingestion.base import Quality
from .library import _sample_coords

log = logging.getLogger(__name__)

GEO_VERSION = "geo-v1"
LANDCOVER_VERSION = "lc-5"  # bump when classify() changes: invalidates cached window sets
MANIFEST_SCHEMA = "sgs-geomosaic-manifest/1"
BAD_QUALITY = (Quality.CLOUD, Quality.SHADOW, Quality.INVALID, Quality.NODATA)
COVER_COLOURS = {
    "v": (20, 90, 40), "u": (235, 235, 235), "d": (30, 80, 80), "w": (40, 80, 160),
    "b": (220, 190, 120),
}  # fmt: skip
# zoom (scale > 1 magnifies) for grids too coarse to find one clean window of native 10 m/px
COARSE_SCALES = {1: (3.0, 2.0), 2: (2.0, 1.5, 1.0)}
MOTIONS = ("hop", "sticky", "fresh")
CHUNK = 200_000  # candidates per matmul block
ROWS = 128  # target rows per cost block
SEAM_POINTS = 8  # samples along a shared border


@dataclass(frozen=True)
class GeoConfig:
    height: int = 1080  # output height; width follows the source aspect
    big: int = 8  # coarse grid (cells per side)
    small: int | None = 16  # fine grid a big block may split into; None = uniform big grid
    coarse: tuple[int, ...] = ()  # coarser grids above ``big`` that may merge, e.g. (1, 2, 4)
    margin: float = 0.04  # split when the small cells' mean cost beats the big cell's by this
    hysteresis: float = 0.01  # a split/merge must beat the margin by this to flip over time
    uniform_max_cost: float = 0.08  # an all-black or all-white cell stays whole up to this cost
    # a cell above the finest grid whose assigned window costs more than this (and more than
    # ``big_slack`` above its best window) splits for the frame: no badly matched big tiles
    big_max_cost: float | None = 0.10
    big_slack: float = 0.03
    # a big cell's mean cost hides a chunk of silhouette clipping its edge: its window must also
    # get every block the size of a ``block_grid`` cell at most ``block_max`` wrong (the bar
    # small tiles meet 95% of the time), or the cell takes another window or splits
    block_grid: int = 8
    block_max: float | None = 0.15
    rot_step: float = 22.5
    scales: tuple[float, ...] = (1.0, 0.85, 0.7, 0.5)  # 1 = native 10 m/px; <1 zooms out
    budget: int = 1_200_000  # approximate candidate positions x rotations x scales per scene
    edge_weight: float = 2.0
    topk: int = 60  # candidates kept per cell: the best window of each of this many places
    topk_pool: int = 600  # ...chosen from this many best windows
    clean_m: float = 300.0  # every window point this far from cloud, shadow and nodata
    strict_from_m: float = 1500.0  # windows at least this wide on the ground use the strict rule
    puff_clear_m: float = 50.0  # strict rule: distance from detected cloud puffs
    min_land: float = 0.25  # share of a window that must be Singapore land
    seam_weight: float = 0.1
    date_weight: float = 0.02
    seam_rounds: int = 2
    stay_bonus: float = 0.02  # sticky: a re-matched cell's previous window gets this discount
    sticky: float | None = 0.03  # None re-matches every cell every frame
    motion: str = "sticky"  # sticky | hop | fresh (see the module docstring)
    hop_memory: int = 8  # hop: a cell's recent windows (last frame's is never re-shown)
    hop_repeat: float = 0.15  # hop: cost added to a window from the cell's recent frames
    hop_bonus: float = 0.03  # hop: discount for a window a neighbouring cell showed last frame
    hop_tolerance: float = 0.1  # hop: a neighbour's window is offered only this close to best
    look_weight: float = 0.3  # hop: cost per unit of mean-colour change (0..1) in the cell
    dark_water_luma: float = 0.28  # water darker than this and green enough reads as vegetation
    dark_water_blue: float = -0.04  # ...green enough: smoothed blue - green below this
    gsd: float = 10.0

    @property
    def rotations(self) -> tuple[float, ...]:
        return tuple(float(r) for r in np.arange(0, 360, self.rot_step))

    @property
    def levels(self) -> tuple[int, ...]:
        """Grids from coarsest to finest; each is half the next."""
        return tuple(sorted({*self.coarse, self.big, *([self.small] if self.small else [])}))

    def scales_for(self, g: int) -> tuple[float, ...]:
        return COARSE_SCALES.get(g, self.scales) if g < self.big else self.scales

    def set_key(self) -> dict:
        keys = (
            "rot_step",
            "scales",
            "budget",
            "clean_m",
            "strict_from_m",
            "puff_clear_m",
        )
        return {k: getattr(self, k) for k in (*keys, "min_land", "gsd", "dark_water_luma",
                                              "dark_water_blue")}  # fmt: skip


# -- 1. frame extraction ------------------------------------------------------------------------
@dataclass
class FrameTarget:
    canvas: Image.Image
    white: np.ndarray  # (H, W) float 0..1
    mask: np.ndarray  # (H, W) bool, white >= 0.5
    edges: np.ndarray  # (H, W) bool, both sides of the mask boundary
    colours: list[tuple[int, int, int]]  # two dominant colours of the source frame


def output_size(src_size: tuple[int, int], height: int) -> tuple[int, int]:
    """Canvas that keeps the source aspect (no letterbox bars), even width."""
    w, h = src_size
    return 2 * round(height * w / h / 2), height


def extract(img: Image.Image, size: tuple[int, int]) -> FrameTarget:
    canvas = fit_to_canvas(img, size)
    white = F.luma(np.asarray(canvas))
    mask = white >= 0.5
    edges = (mask ^ binary_dilation(mask)) | (mask ^ ~binary_dilation(~mask))
    pal = img.convert("RGB").quantize(2).getpalette()[:6]
    return FrameTarget(canvas, white, mask, edges, [tuple(pal[i : i + 3]) for i in (0, 3)])


def grid_boxes(size: tuple[int, int], g: int) -> list[tuple[int, int, int, int]]:
    W, H = size
    xs = [round(i * W / g) for i in range(g + 1)]
    ys = [round(j * H / g) for j in range(g + 1)]
    return [(xs[i], ys[j], xs[i + 1], ys[j + 1]) for j in range(g) for i in range(g)]


def grid_targets(ft: FrameTarget, g: int, desc: tuple[int, int]):
    """Per cell of a g x g grid: white share and edge share on the descriptor point grid."""
    dw, dh = desc
    t, e = [], []
    boxes = grid_boxes(ft.canvas.size, g)
    for x0, y0, x1, y1 in boxes:
        for arr, out in ((ft.white, t), (ft.edges.astype(np.float32), e)):
            im = Image.fromarray(arr[y0:y1, x0:x1].astype(np.float32), mode="F")
            out.append(np.asarray(im.resize((dw, dh), Image.Resampling.BOX)).ravel())
    return np.clip(np.array(t), 0, 1), np.clip(np.array(e), 0, 1), boxes


# -- 2. land cover --------------------------------------------------------------------------------
def cloud_puffs(img: np.ndarray, luma: np.ndarray | None = None) -> np.ndarray:
    """Small fair-weather clouds the SCL misses: soft, bluish-white blobs over vegetation.

    A pixel is a puff when its smoothed brightness stands 0.08 above the local mean (410 m), it is
    not redder than it is blue (sand, paths and roofs are), the blob survives a 3x3 opening (roads
    and paths are thin), and the neighbourhood is mostly dark vegetation (so town roofs are not).
    """
    rgb = np.moveaxis(img, 0, -1).astype(np.float32) / 255
    luma = F.luma(np.moveaxis(img, 0, -1)) if luma is None else luma
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    soft = gaussian_filter(luma, 1.5)
    puff = (soft - uniform_filter(luma, 41) > 0.08) & (b >= r - 0.01)
    puff = binary_opening(puff, np.ones((3, 3), bool))
    veg = ((g > r) & (luma < 0.35)).astype(np.float32)
    return puff & (uniform_filter(veg, 41) > 0.4)


def classify(
    img: np.ndarray, scl: np.ndarray, quality: np.ndarray, land: np.ndarray, cfg: GeoConfig
):
    """Land-cover layers on the prepared grid. ``img`` (3, H, W) uint8, others (H, W)."""
    luma = F.luma(np.moveaxis(img, 0, -1))
    m = uniform_filter(luma, 5)
    sd = np.sqrt(np.maximum(uniform_filter(luma**2, 5) - m**2, 0))
    bare = (scl == 5) & (m > 0.5) & (sd < 0.06)
    urban = (scl == 5) & ~bare
    veg = scl == 4
    water = scl == 6
    # dark water looks like vegetation (reservoirs, mangrove creeks, shaded sea); bright or blue
    # water does not, so it counts as neither
    blue_green = uniform_filter(img[2].astype(np.float32) - img[1], 5) / 255
    dark = water & (m < cfg.dark_water_luma) & (blue_green < cfg.dark_water_blue)
    bad = np.isin(quality, BAD_QUALITY)
    ok_place = (land == 1) | water
    clean = (distance_transform_edt(~bad) > cfg.clean_m / cfg.gsd) & ok_place
    # big windows also keep clear of small cloud puffs the SCL misses
    strict = clean & (distance_transform_edt(~cloud_puffs(img, luma)) > cfg.puff_clear_m / cfg.gsd)
    f32 = lambda a: a.astype(np.float32)  # noqa: E731
    return {
        "u": f32(urban), "v": f32(veg), "d": f32(dark), "w": f32(water & ~dark), "b": f32(bare),
        "o": f32(0.2 * dark + (water & ~dark) + bare), "allowed": f32(clean),
        "strict": f32(strict),
        "land": f32(land == 1),
    }  # fmt: skip


@dataclass
class Scene:
    id: str
    date: str
    img: np.ndarray  # (3, H, W) uint8, untouched prepared imagery
    transform: object  # affine, SVY21
    layers: dict
    info: dict = field(default_factory=dict)  # platform, scene cloud cover, attribution


def load_scene(scene_id: str, cfg: GeoConfig, coverage_svy21=None) -> Scene:
    import rasterio
    import rasterio.features
    import rasterio.warp

    from . import boundary, geo

    prep = config.scenes_dir() / scene_id
    raw = config.source_dir() / "sentinel-2" / scene_id
    with rasterio.open(prep / "image.tif") as s:
        img, T, crs, shape = s.read(), s.transform, s.crs, (s.height, s.width)
    with rasterio.open(prep / "quality.tif") as s:
        q = s.read(1)
    scl = np.zeros(shape, np.uint8)
    with rasterio.open(raw / "scl.tif") as s:
        rasterio.warp.reproject(
            s.read(1), scl, src_transform=s.transform, src_crs=s.crs,
            dst_transform=T, dst_crs=crs, resampling=rasterio.warp.Resampling.nearest,
        )  # fmt: skip
    if coverage_svy21 is None:
        coverage_svy21 = geo.transform_geom(
            boundary.coverage_geometry(boundary.load_planning_areas(boundary.default_path())),
            geo.WGS84,
            geo.SVY21,
        )
    land = rasterio.features.rasterize(
        [(coverage_svy21, 1)], out_shape=shape, transform=T, dtype="uint8"
    )
    prov = json.loads((prep / "provenance.json").read_text())
    date = str(prov.get("acquisition_date", ""))[:10]
    info = {
        "platform": str(prov.get("platform", "sentinel-2")),
        "scene_cloud_pct": prov.get("scene_cloud_cover_pct"),
        "attribution": prov.get("attribution"),
    }
    return Scene(scene_id, date, img, T, classify(img, scl, q, land, cfg), info)


# -- 3. candidate windows -----------------------------------------------------------------------
def desc_size(cell_w: int) -> tuple[int, int]:
    dw = int(np.clip(cell_w // 6, 8, 24))
    return dw, max(4, round(dw * 9 / 16))


@dataclass
class WindowSet:
    grid: int
    cell_px: tuple[int, int]
    desc: tuple[int, int]
    meta: np.ndarray  # (N, 5): centre x, centre y (SVY21 m), scale, rotation, scene index
    D: np.ndarray  # (2, N, dw*dh) float32: urban, neither

    def __len__(self) -> int:
        return len(self.meta)

    def cost(self, t: np.ndarray, e: np.ndarray, edge_weight: float) -> np.ndarray:
        """(B, N) mean weighted cost. Linear in the descriptors, so it is a few matmuls."""
        wt = 1 + edge_weight * np.minimum(e * 4, 1)
        norm = wt.sum(1, keepdims=True)
        k1 = (wt * (1 - t)).astype(np.float32)
        k2 = (wt * t).astype(np.float32)
        out = np.empty((len(t), len(self)), np.float32)
        for s in range(0, len(self), CHUNK):
            out[:, s : s + CHUNK] = (k1 - k2) @ self.D[0, s : s + CHUNK].T
            out[:, s : s + CHUNK] += k1 @ self.D[1, s : s + CHUNK].T
        return (out + k2.sum(1, keepdims=True)) / norm

    def ground_size(self, c: int, box_px: tuple[int, int], gsd: float) -> tuple[float, float]:
        s = self.meta[c, 2]
        return box_px[0] * gsd / s, box_px[1] * gsd / s

    def radius(self, c: int, gsd: float) -> float:
        """Exclusion disc on the ground: two chosen windows' discs may not overlap."""
        return 0.3 * self.cell_px[0] * gsd / self.meta[c, 2]

    def side(self, c: np.ndarray, side: str) -> np.ndarray:
        """(2, len(c), L) descriptor values along one side, in output orientation."""
        dw, dh = self.desc
        d = self.D[:, c].reshape(2, len(c), dh, dw)
        return {"top": d[:, :, 0], "bottom": d[:, :, -1], "left": d[:, :, :, 0],
                "right": d[:, :, :, -1]}[side]  # fmt: skip


def scene_candidates(scene: Scene, cell_px, desc, cfg: GeoConfig, scales=None):
    lc, T = scene.layers, scene.transform
    h_px, w_px = lc["u"].shape
    dw, dh = desc
    area = h_px * w_px * cfg.gsd**2
    scales = cfg.scales if scales is None else scales
    stride = max(np.sqrt(area / (cfg.budget / (len(cfg.rotations) * len(scales)))), 5 * cfg.gsd)
    metas, descs = [], []
    for scale in scales:
        w, h = cell_px[0] * cfg.gsd / scale, cell_px[1] * cfg.gsd / scale
        rule = lc["strict"] if w >= cfg.strict_from_m else lc["allowed"]
        sig = max((w / dw) / cfg.gsd / 2, 0.5)
        sm = {k: gaussian_filter(lc[k], sig) for k in ("u", "o")}
        xs = np.arange(T.c + w / 2, T.c + w_px * cfg.gsd - w / 2, stride)
        ys = np.arange(T.f - h_px * cfg.gsd + w / 2, T.f - w / 2, stride)
        cx, cy = (a.ravel() for a in np.meshgrid(xs, ys))
        for rot in cfg.rotations:
            rc = np.stack(
                [_sample_coords(T, x, y, w, h, rot, dw, dh) for x, y in zip(cx, cy, strict=True)], 1
            )
            flat = rc.reshape(2, -1)
            ok = map_coordinates(rule, flat, order=0, cval=0).reshape(len(cx), -1)
            land = map_coordinates(lc["land"], flat, order=0, cval=0).reshape(len(cx), -1)
            keep = (ok.min(1) == 1) & (land.mean(1) >= cfg.min_land)
            if not keep.any():
                continue
            sub = rc[:, keep].reshape(2, -1)
            descs.append(
                np.stack(
                    [map_coordinates(sm[k], sub, order=1).reshape(keep.sum(), -1) for k in "uo"]
                ).astype(np.float16)
            )
            n = int(keep.sum())
            metas.append(np.stack([cx[keep], cy[keep], np.full(n, scale), np.full(n, rot)], 1))
    if not metas:
        return np.zeros((0, 4)), np.zeros((2, 0, dw * dh), np.float16)
    return np.concatenate(metas), np.concatenate(descs, axis=1)


def cache_dir() -> Path:
    return config.data_dir() / "processed" / "geomosaic"


def build_set(scenes: list[Scene], g: int, size: tuple[int, int], cfg: GeoConfig) -> WindowSet:
    """All candidate windows for a g x g grid cell, cached by scenes and settings."""
    cell_px = (size[0] // g, size[1] // g)
    desc = desc_size(cell_px[0])
    key = {
        "v": GEO_VERSION,
        "lc": LANDCOVER_VERSION,
        "scenes": [s.id for s in scenes],
        "cell": cell_px,
        **cfg.set_key(),
        "scales": list(cfg.scales_for(g)),
    }
    digest = hashlib.sha1(json.dumps(key, sort_keys=True).encode()).hexdigest()[:12]
    path = cache_dir() / f"set_{g}_{cell_px[0]}x{cell_px[1]}_{digest}.npz"
    if path.exists():
        z = np.load(path)
        log.info("window set %dx%d: %d candidates (cached)", g, g, len(z["meta"]))
        return WindowSet(g, cell_px, desc, z["meta"], z["D"].astype(np.float32))
    t0 = time.perf_counter()
    metas, descs = [], []
    for si, sc in enumerate(scenes):
        m, d = scene_candidates(sc, cell_px, desc, cfg, cfg.scales_for(g))
        metas.append(np.c_[m, np.full(len(m), si)])
        descs.append(d)
    meta = np.concatenate(metas)
    D = np.concatenate(descs, axis=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, D=D, meta=meta)
    (path.with_suffix(".json")).write_text(json.dumps(key, indent=2))
    log.info(
        "window set %dx%d: cell %s px, desc %s, %d candidates (%.0fs)",
        g, g, cell_px, desc, len(meta), time.perf_counter() - t0,
    )  # fmt: skip
    return WindowSet(g, cell_px, desc, meta, D.astype(np.float32))


# -- 4/5. layout, assignment and seams ------------------------------------------------------------
@dataclass
class Cell:
    box: tuple[int, int, int, int]
    grid: int  # which window set
    cand: int = -1
    anchor: np.ndarray | None = None  # target when the window was chosen
    cost: float = 0.0
    top: tuple | None = None  # (candidates, costs) considered by the seam pass


@dataclass
class StepResult:
    cells: list[Cell]
    changed: list[tuple[int, int, int, int]]  # boxes whose window changed
    metrics: dict = field(default_factory=dict)


class Occupancy:
    """Chosen windows as ground discs, in spatial-hash bins, so overlap checks stay local."""

    def __init__(self, bin_m: float):
        self.bin = bin_m
        self.bins: dict[tuple[int, int], dict] = {}
        self.where: dict = {}

    def _b(self, x, y):
        return int(x // self.bin), int(y // self.bin)

    def free(self, x: float, y: float, r: float, exclude=None) -> bool:
        bx, by = self._b(x, y)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for k, (ux, uy, ur) in self.bins.get((bx + dx, by + dy), {}).items():
                    if k != exclude and (x - ux) ** 2 + (y - uy) ** 2 < (r + ur) ** 2:
                        return False
        return True

    def free_many(self, x: np.ndarray, y: np.ndarray, r: np.ndarray, exclude=None) -> np.ndarray:
        """``free`` for many discs at once (same neighbouring-bin rule)."""
        held = [
            (*v, b) for b, d in self.bins.items() for k, v in d.items() if k != exclude
        ]  # fmt: skip
        if not held:
            return np.ones(len(x), bool)
        ux, uy, ur, ub = (np.array(a) for a in zip(*held, strict=True))
        ub = np.array(list(ub)).reshape(-1, 2)
        bx, by = np.floor_divide(x, self.bin).astype(int), np.floor_divide(y, self.bin).astype(int)
        near = (np.abs(bx[:, None] - ub[None, :, 0]) <= 1) & (
            np.abs(by[:, None] - ub[None, :, 1]) <= 1
        )
        hit = (x[:, None] - ux) ** 2 + (y[:, None] - uy) ** 2 < (r[:, None] + ur) ** 2
        return ~(near & hit).any(1)

    def add(self, key, x, y, r) -> None:
        self.remove(key)
        b = self._b(x, y)
        self.bins.setdefault(b, {})[key] = (x, y, r)
        self.where[key] = b

    def remove(self, key) -> None:
        b = self.where.pop(key, None)
        if b is not None:
            self.bins[b].pop(key, None)


def neighbours(boxes: list[tuple[int, int, int, int]]) -> list[list[tuple[int, str, str, tuple]]]:
    """For each box: (other index, my side, their side, (lo, hi) shared span in px)."""
    b = np.array(boxes)
    out: list[list] = [[] for _ in boxes]
    for i, (x0, y0, x1, y1) in enumerate(boxes):
        lo_y, hi_y = np.maximum(b[:, 1], y0), np.minimum(b[:, 3], y1)
        lo_x, hi_x = np.maximum(b[:, 0], x0), np.minimum(b[:, 2], x1)
        for j in np.flatnonzero((b[:, 0] == x1) & (hi_y > lo_y)):
            out[i].append((int(j), "right", "left", (int(lo_y[j]), int(hi_y[j]))))
        for j in np.flatnonzero((b[:, 2] == x0) & (hi_y > lo_y)):
            out[i].append((int(j), "left", "right", (int(lo_y[j]), int(hi_y[j]))))
        for j in np.flatnonzero((b[:, 1] == y1) & (hi_x > lo_x)):
            out[i].append((int(j), "bottom", "top", (int(lo_x[j]), int(hi_x[j]))))
        for j in np.flatnonzero((b[:, 3] == y0) & (hi_x > lo_x)):
            out[i].append((int(j), "top", "bottom", (int(lo_x[j]), int(hi_x[j]))))
    return out


def _profile(ws: WindowSet, cands: np.ndarray, box, side: str, span) -> np.ndarray:
    """(2, len(cands), SEAM_POINTS) land cover along ``span`` of one side of ``box``."""
    vals = ws.side(cands, side)  # (2, K, L)
    L = vals.shape[-1]
    lo, hi = (box[1], box[3]) if side in ("left", "right") else (box[0], box[2])
    px = span[0] + (np.arange(SEAM_POINTS) + 0.5) * (span[1] - span[0]) / SEAM_POINTS
    pos = np.clip((px - lo) / (hi - lo) * L - 0.5, 0, L - 1)
    i0 = np.floor(pos).astype(int)
    i1 = np.minimum(i0 + 1, L - 1)
    f = pos - i0
    return vals[..., i0] * (1 - f) + vals[..., i1] * f


class GeoMatcher:
    """Frame-by-frame quadtree layout and window choice. Deterministic.

    Cells are keyed ``(grid, index)``. Each frame: refresh the cached top-k candidates of every
    cell whose target moved, decide the layout from the root grid down (split where the four
    smaller cells beat their parent by ``margin``), then re-match the cells that need it (new in
    the layout, target moved, or every cell in ``hop`` and ``fresh`` modes).
    """

    def __init__(self, scenes: list[Scene], sets: dict[int, WindowSet], cfg: GeoConfig, size):
        if cfg.motion not in MOTIONS:
            raise ValueError(f"motion must be one of {MOTIONS}")
        self.scenes, self.sets, self.cfg, self.size = scenes, sets, cfg, size
        self.levels = [g for g in cfg.levels if g in sets]
        self.boxes = {g: grid_boxes(size, g) for g in self.levels}
        bin_m = max(
            ws.cell_px[0] * cfg.gsd / float(ws.meta[:, 2].min()) for ws in sets.values() if len(ws)
        )
        self.occ = Occupancy(bin_m * 0.6)
        self.split: dict = {}  # (grid, index) -> split last frame
        self.costs: dict = {}  # (grid, index) -> (top-k candidates, costs, target, edges)
        self.cells: dict = {}  # (grid, index) -> Cell
        self.frame = 0
        self.history: dict = {}  # hop: (grid, index) -> windows shown in its last frames
        self.spot_ids: dict = {}  # grid -> place id per window
        self.looks: dict = {}  # hop: (grid, cand) -> mean colour 0..1
        self.adjust: dict = {}  # this frame: key -> (candidates, score adjustment)
        self.avoid: dict = {}  # key -> a window this frame must not show (patching: next frame's)
        self.targets: dict = {}  # this frame: grid -> (targets, edges) per cell

    # keys and geometry
    def kids(self, key) -> list:
        g, i = key
        n = self.levels[self.levels.index(g) + 1]
        f = n // g
        bx, by = i % g, i // g
        return [(n, (by * f + dy) * n + bx * f + dx) for dy in range(f) for dx in range(f)]

    def _disc(self, cell: Cell):
        ws = self.sets[cell.grid]
        x, y = ws.meta[cell.cand, :2]
        return x, y, ws.radius(cell.cand, self.cfg.gsd)

    def _free(self, key, grid: int, c: int) -> bool:
        ws = self.sets[grid]
        x, y = ws.meta[c, :2]
        return self.occ.free(x, y, ws.radius(c, self.cfg.gsd), exclude=key)

    def _take(self, key, cell: Cell, c: int, cost: float, anchor) -> None:
        cell.cand, cell.cost, cell.anchor = int(c), float(cost), anchor
        self.occ.add(key, *self._disc(cell))

    def _release(self, key) -> Cell | None:
        self.occ.remove(key)
        return self.cells.pop(key, None)

    @staticmethod
    def _changed(a, b, sticky) -> bool:
        return a is None or sticky is None or float(np.abs(a - b).mean()) > sticky

    def _spots(self, grid: int) -> np.ndarray:
        """Place id of every window: ground cells of half a native cell width (at most 1 km).
        Windows of one place differ only in rotation, zoom or date."""
        if grid not in self.spot_ids:
            ws = self.sets[grid]
            size = min(0.5 * ws.cell_px[0] * self.cfg.gsd, 1000.0)
            ij = np.floor(ws.meta[:, :2] / size).astype(np.int64)
            self.spot_ids[grid] = ij[:, 0] * 1_000_003 + ij[:, 1]
        return self.spot_ids[grid]

    def _costs(self, grid: int, t: np.ndarray, e: np.ndarray):
        """Per target row: the best window of each of ``topk`` different places, best first.

        Keeping one window per place (rather than the top windows overall, which are mostly
        rotations, zooms and dates of a few spots) means a neighbour taking one spot costs a
        cell one candidate, not a dozen.
        """
        ws = self.sets[grid]
        spots = self._spots(grid)
        pool = min(max(self.cfg.topk_pool, self.cfg.topk), len(ws))
        k = min(self.cfg.topk, len(ws))
        idx, val = [], []
        for s in range(0, len(t), ROWS):
            c = ws.cost(t[s : s + ROWS], e[s : s + ROWS], self.cfg.edge_weight)
            part = np.argpartition(c, pool - 1, axis=1)[:, :pool]
            pv = np.take_along_axis(c, part, 1)
            o = np.argsort(pv, axis=1, kind="stable")
            part, pv = np.take_along_axis(part, o, 1), np.take_along_axis(pv, o, 1)
            for r in range(len(part)):
                _, first = np.unique(spots[part[r]], return_index=True)
                keep = np.sort(first)[:k]
                if len(keep) < k:  # fewer places than k: fill with the next best windows
                    rest = np.setdiff1d(np.arange(len(part[r])), keep)[: k - len(keep)]
                    keep = np.sort(np.concatenate([keep, rest]))
                idx.append(part[r, keep])
                val.append(pv[r, keep])
        return np.array(idx), np.array(val)

    def _layout(self, key, first: bool) -> tuple[float, list]:
        """(cost, active cells) of the best layout under ``key``."""
        idx, val, t, e = self.costs[key]
        if key[0] == self.levels[-1]:
            return float(val[0]), [key]
        ok = self._block_ok(key, idx, self._now(key))  # no window that fits locally: split
        own = float(val[ok][0]) if ok.any() else np.inf
        parts = [self._layout(k, first) for k in self.kids(key)]
        below = float(np.mean([p[0] for p in parts]))
        was = self.split.get(key, False)
        cfg = self.cfg
        edge = cfg.margin if first else cfg.margin + (-cfg.hysteresis if was else cfg.hysteresis)
        # an all-black or all-white cell has no edge to draw: one big window reads better than
        # many small ones, as long as it is nearly all the right land cover
        uniform = (t.max() < 0.02 or t.min() > 0.98) and e.max() == 0
        now = own - below > edge and not (uniform and own <= cfg.uniform_max_cost)
        self.split[key] = now
        return (below, [k for p in parts for k in p[1]]) if now else (own, [key])

    def _now(self, key) -> np.ndarray:
        """This frame's target of a cell (its cached candidates may have been chosen for an
        older one, up to ``sticky`` away on average but more in one block)."""
        return self.targets[key[0]][0][key[1]]

    def _block_ok(self, key, idx: np.ndarray, t: np.ndarray) -> np.ndarray:
        """Which windows of a big cell get every ``block_grid``-sized block of it at most
        ``block_max`` wrong (vegetation or bare ground under white, built-up under black)."""
        cfg = self.cfg
        ws = self.sets[key[0]]
        dw, dh = ws.desc
        n = min(cfg.block_grid // key[0], dw, dh)
        if cfg.block_max is None or n < 2 or not len(idx):
            return np.ones(len(idx), bool)
        d = ws.D[:, idx]
        err = ((1 - t) * (d[0] + d[1]) + t * (1 - d[0])).reshape(len(idx), dh, dw)
        r = np.linspace(0, dh, n + 1).round().astype(int)
        c = np.linspace(0, dw, n + 1).round().astype(int)
        blocks = np.add.reduceat(np.add.reduceat(err, r[:-1], 1), c[:-1], 2)
        return (blocks / np.outer(np.diff(r), np.diff(c))).max((1, 2)) <= cfg.block_max

    def look(self, grid: int, c: int) -> np.ndarray:
        """Mean colour of a window (6 x 4 sample points), cached."""
        k = (grid, int(c))
        if k not in self.looks:
            ws = self.sets[grid]
            cx, cy, scale, rot, si = ws.meta[c]
            gw, gh = ws.ground_size(int(c), ws.cell_px, self.cfg.gsd)
            sc = self.scenes[int(si)]
            rc = _sample_coords(sc.transform, cx, cy, gw, gh, rot, 6, 4).reshape(2, -1)
            self.looks[k] = np.array(
                [map_coordinates(sc.img[b], rc, order=0).mean() / 255 for b in range(3)]
            )
        return self.looks[k]

    def _hop_entry(self, key, entry, hops: list[int]):
        """Add neighbours' last windows to a cell's candidates, with their own costs."""
        idx, val, t, e = entry
        extra = np.array([c for c in hops if c not in set(idx.tolist())], dtype=idx.dtype)
        if len(extra):
            ws = self.sets[key[0]]
            sub = WindowSet(ws.grid, ws.cell_px, ws.desc, ws.meta[extra], ws.D[:, extra])
            cost = sub.cost(t[None], e[None], self.cfg.edge_weight)[0]
            fits = cost <= val[0] + self.cfg.hop_tolerance  # never a badly matched neighbour
            idx = np.concatenate([idx, extra[fits]])
            val = np.concatenate([val, cost[fits]])
        return idx, val, t, e

    def step(self, ft: FrameTarget) -> StepResult:
        cfg = self.cfg
        t0 = time.perf_counter()
        fresh = cfg.motion == "fresh"
        hop = cfg.motion == "hop"
        targets = {g: grid_targets(ft, g, self.sets[g].desc)[:2] for g in self.levels}
        self.targets = targets  # this frame's; cached candidate lists may hold an older target
        for g in self.levels:  # refresh cached candidates where the target moved
            t, e = targets[g]
            rows = [
                i
                for i in range(g * g)
                if fresh or (g, i) not in self.costs
                or self._changed(self.costs[(g, i)][2], t[i], cfg.sticky)
            ]  # fmt: skip
            if rows:
                idx, val = self._costs(g, t[rows], e[rows])
                for n, i in enumerate(rows):
                    self.costs[(g, i)] = (idx[n], val[n], t[i], e[i])
        first = not self.cells
        root = self.levels[0]
        active = [k for i in range(root * root) for k in self._layout((root, i), first)[1]]
        before = {k: c.cand for k, c in self.cells.items()}
        # fresh: no carry-over. The previous frame's windows become ghost discs, so no cell can
        # take a window on (or overlapping) ground shown in the previous frame.
        ghosts = []
        if fresh and self.cells:
            ghosts = [("P", n) for n in range(len(self.cells))]
            discs = [self._disc(c) for c in self.cells.values()]
            for key in list(self.cells):
                self._release(key)
            for key, d in zip(ghosts, discs, strict=True):
                self.occ.add(key, *d)
        keep = set(active)
        for key in [k for k in self.cells if k not in keep]:
            self._release(key)
        todo: dict = {}  # key -> (top-k candidates, their costs, target, edges)
        for key in active:
            g, i = key
            t, e = targets[g][0][i], targets[g][1][i]
            cell = self.cells.get(key)
            if cell is None or hop or self._changed(cell.anchor, t, cfg.sticky):
                todo[key] = (*self.costs[key][:2], t, e)
        prev = {key: self.cells[key].cand for key in todo if key in self.cells}
        self.adjust = {}
        if hop:
            self._hop_scores(todo, prev)
        for key in todo:
            self._release(key)
        self._assign_levels(todo, prev, hop)
        t1 = time.perf_counter()
        seam_moves = self._seams(set(todo), prev)
        for key in ghosts:
            self.occ.remove(key)
        if hop:
            for key in list(self.history):
                if key not in self.cells:
                    del self.history[key]
            for key, cell in self.cells.items():
                self.history[key] = (self.history.get(key, []) + [cell.cand])[-cfg.hop_memory :]
        changed = [
            self.cells[key].box for key in todo if before.get(key, -1) != self.cells[key].cand
        ]
        cells = [self.cells[k] for k in sorted(self.cells, key=lambda k: self.cells[k].box[::-1])]
        scene_of = [int(self.sets[c.grid].meta[c.cand, 4]) for c in cells]
        finest = self.levels[-1]
        metrics = {
            "tiles": len(cells),
            "big_tiles": sum(1 for c in cells if c.grid < finest or len(self.levels) == 1),
            "largest_grid": min(c.grid for c in cells),
            "rematched_cells": len(todo),
            "window_changes": len(changed),
            "seam_moves": seam_moves,
            "mean_cost": float(np.mean([c.cost for c in cells])),
            "dates_used": len(set(scene_of)),
            "match_s": round(t1 - t0, 3),
        }
        self.frame += 1
        return StepResult(cells, changed, metrics)

    def _hop_scores(self, todo: dict, prev: dict) -> None:
        """Hop: add neighbours' last windows as candidates; ban the cell's recent windows, favour
        neighbours' windows and windows that look like the one being replaced."""
        cfg = self.cfg
        keys = [k for k in todo if k in prev]
        nbrs = neighbours([self.cells[k].box for k in keys])
        for n, key in enumerate(keys):
            hops = [prev[keys[j]] for j, *_ in nbrs[n] if keys[j][0] == key[0]]
            todo[key] = idx_val = self._hop_entry(key, todo[key], hops)
            idx = idx_val[0]
            adj = np.zeros(len(idx))
            adj[np.isin(idx, self.history.get(key, []))] += cfg.hop_repeat
            adj[idx == prev[key]] = np.inf  # never last frame's window: no carry-over
            adj[np.isin(idx, hops)] -= cfg.hop_bonus
            if cfg.look_weight:
                was = self.look(key[0], prev[key])
                looks = np.array([self.look(key[0], c) for c in idx])
                adj += cfg.look_weight * np.abs(looks - was).mean(1)
            self.adjust[key] = adj

    def _delta(self, key, idx: np.ndarray, prev: dict) -> np.ndarray:
        """Score adjustment of a cell's candidates: hop scores, or the sticky stay bonus."""
        if key in self.adjust:
            return self.adjust[key]
        out = np.zeros(len(idx))
        if key in prev:
            out[idx == prev[key]] -= self.cfg.stay_bonus
        return out

    def _assign_levels(self, todo: dict, prev: dict, hop: bool) -> None:
        """Assign the coarsest cells first (they have the fewest good windows, and small cells
        would otherwise take their ground). A big cell left with a poor window splits into its
        layout below for this frame. Updates ``todo`` in place to the cells actually matched."""
        cfg = self.cfg
        finest = self.levels[-1]
        for g in self.levels:
            batch = {k: v for k, v in todo.items() if k[0] == g}
            if not batch:
                continue
            for key, (idx, _, t, _) in batch.items():  # big cells: locally poor windows are out
                ok = self._block_ok(key, idx, t)
                if not ok.all():
                    adj = self._delta(key, idx, prev).astype(np.float64)
                    adj[~ok] = np.inf
                    self.adjust[key] = adj
            self._assign(batch, prev)
            if g == finest:
                continue
            for key in batch:
                cell = self.cells.get(key)
                if cell is None:
                    continue
                best = float(self.costs[key][1][0])
                cap = (
                    np.inf
                    if cfg.big_max_cost is None
                    else max(cfg.big_max_cost, best + cfg.big_slack)
                )
                fits = self._block_ok(key, np.array([cell.cand]), batch[key][2])[0]
                if cell.cost <= cap and fits:
                    continue
                self._release(key)
                del todo[key]
                self.split[key] = True
                new = {}
                for kid in self.kids(key):
                    for k in self._layout(kid, False)[1]:
                        new[k] = (*self.costs[k][:2], self._now(k), self.targets[k[0]][1][k[1]])
                        hist = self.history.get(k) if hop else None
                        if hist:  # it was on screen last frame: same no-repeat rules
                            adj = np.zeros(len(new[k][0]))
                            adj[np.isin(new[k][0], hist)] += cfg.hop_repeat
                            adj[new[k][0] == hist[-1]] = np.inf
                            self.adjust[k] = adj
                todo.update(new)

    def _assign(self, todo: dict, prev: dict) -> None:
        """Greedy over (cell, candidate) pairs by adjusted cost (see ``_delta``)."""
        for key, (idx, *_) in todo.items():
            if key in self.avoid:
                adj = self._delta(key, idx, prev).astype(np.float64)
                adj[idx == self.avoid[key]] = np.inf
                self.adjust[key] = adj
        pairs = []
        for key, (idx, val, _, _) in todo.items():
            v = val.astype(np.float64) + self._delta(key, idx, prev)
            pairs += [(float(v[n]), key, int(idx[n]), float(val[n])) for n in range(len(idx))]
        pairs.sort(key=lambda p: (p[0], p[1], p[2]))
        for score, key, c, cost in pairs:
            if score == np.inf:
                continue
            if key not in self.cells and self._free(key, key[0], c):
                self._new_cell(key, c, cost, todo[key])
        missing = [k for k in todo if k not in self.cells]  # top-k exhausted: full rows
        rows = {}
        for g in sorted({k[0] for k in missing}):
            keys = [k for k in missing if k[0] == g]
            for s in range(0, len(keys), 16):  # one matmul per 16 cells, not one per cell
                part = keys[s : s + 16]
                t = np.stack([todo[k][2] for k in part])
                e = np.stack([todo[k][3] for k in part])
                rows.update(zip(part, self.sets[g].cost(t, e, self.cfg.edge_weight), strict=True))
        for key in missing:
            row = rows[key]
            banned = [self.avoid[key]] if key in self.avoid else []
            if key in self.adjust and self.history.get(key):
                banned.append(self.history[key][-1])
            c = self._best_free(key, row, banned)
            if c is not None:
                self._new_cell(key, c, float(row[c]), todo[key])

    def _best_free(self, key, row: np.ndarray, banned: list[int]) -> int | None:
        """Lowest-cost window (stable order) that is free on the ground and not ``banned``."""
        ws = self.sets[key[0]]
        radius = 0.3 * ws.cell_px[0] * self.cfg.gsd / ws.meta[:, 2]
        step = 20_000

        def orders():
            if len(row) > 2 * step:  # usually a free window is among the best few: sort those
                head = np.argpartition(row, step)[:step]
                yield head[np.lexsort((head, row[head]))]
            yield np.argsort(row, kind="stable")  # only when none of those is free

        for order in orders():
            for s in range(0, len(order), 2_000):  # small chunks: a free one is usually early
                c = order[s : s + 2_000]
                ok = self.occ.free_many(ws.meta[c, 0], ws.meta[c, 1], radius[c], exclude=key)
                ok &= ~np.isin(c, banned)
                if ok.any():
                    return int(c[np.argmax(ok)])
        return None

    def _new_cell(self, key, c: int, cost: float, entry) -> None:
        idx, val, t, _ = entry
        cell = Cell(self.boxes[key[0]][key[1]], key[0])
        cell.top = (idx, val)
        self.cells[key] = cell
        self._take(key, cell, c, cost, t)

    def _seams(self, keys: set, prev: dict) -> int:
        """Re-pick re-matched cells among their best windows to continue neighbours' land cover."""
        cfg = self.cfg
        if not keys or (cfg.seam_weight <= 0 and cfg.date_weight <= 0):
            return 0
        order = sorted(self.cells, key=lambda k: self.cells[k].box[::-1])
        pos = {k: n for n, k in enumerate(order)}
        nbrs = neighbours([self.cells[k].box for k in order])
        moves = 0
        for _ in range(cfg.seam_rounds):
            moved = 0
            for key in sorted(keys, key=lambda k: pos[k]):
                cell = self.cells[key]
                ws = self.sets[cell.grid]
                cands, base = cell.top
                adj = self._delta(key, cands, prev)
                score = base.astype(np.float64) + (adj if len(adj) == len(cands) else 0)
                for j, mine, theirs, span in nbrs[pos[key]]:
                    other = self.cells[order[j]]
                    ows = self.sets[other.grid]
                    a = _profile(ws, cands, cell.box, mine, span)
                    b = _profile(ows, np.array([other.cand]), other.box, theirs, span)
                    score += cfg.seam_weight * np.abs(a - b).mean(axis=(0, 2)) / len(nbrs[pos[key]])
                    diff_date = ws.meta[cands, 4] != ows.meta[other.cand, 4]
                    score += cfg.date_weight * diff_date / len(nbrs[pos[key]])
                for n in np.argsort(score, kind="stable"):
                    c = int(cands[n])
                    if c == cell.cand or score[n] == np.inf:
                        break
                    if self._free(key, cell.grid, c):
                        self._take(key, cell, c, float(base[n]), cell.anchor)
                        moved += 1
                        break
            moves += moved
            if not moved:
                break
        return moves


# -- 6. render ----------------------------------------------------------------------------------
class GeoCompositor:
    """Keeps the frame canvas and the urban mask; re-renders only boxes whose window changed."""

    def __init__(self, scenes: list[Scene], sets: dict[int, WindowSet], cfg: GeoConfig, size):
        self.scenes, self.sets, self.cfg = scenes, sets, cfg
        self.frame = np.zeros((size[1], size[0], 3), np.uint8)
        self.urban = np.zeros((size[1], size[0]), bool)
        self.cover = np.zeros((size[1], size[0], 3), np.uint8)
        self.drawn: dict = {}  # box -> (grid, cand)

    def window(self, cell: Cell, *, cover: bool = False):
        ws = self.sets[cell.grid]
        cx, cy, scale, rot, si = ws.meta[cell.cand]
        sc = self.scenes[int(si)]
        x0, y0, x1, y1 = cell.box
        pw, ph = x1 - x0, y1 - y0
        gw, gh = pw * self.cfg.gsd / scale, ph * self.cfg.gsd / scale
        rc = _sample_coords(sc.transform, cx, cy, gw, gh, rot, pw, ph)
        rgb = np.stack([map_coordinates(sc.img[k], rc, order=1, prefilter=False) for k in range(3)])
        urban = map_coordinates(sc.layers["u"], rc, order=0) > 0.5
        col = None
        if cover:
            col = np.zeros((ph, pw, 3), np.uint8)
            for k, c in COVER_COLOURS.items():
                col[map_coordinates(sc.layers[k], rc, order=0) > 0.5] = c
        return rgb.transpose(1, 2, 0).astype(np.uint8), urban, col

    def render(self, cells: list[Cell], *, cover: bool = False) -> np.ndarray:
        boxes = {c.box for c in cells}
        for box in [b for b in self.drawn if b not in boxes]:
            del self.drawn[box]
        for c in cells:
            if self.drawn.get(c.box) == (c.grid, c.cand) and not cover:
                continue
            rgb, urban, col = self.window(c, cover=cover)
            x0, y0, x1, y1 = c.box
            self.frame[y0:y1, x0:x1] = rgb
            self.urban[y0:y1, x0:x1] = urban
            if col is not None:
                self.cover[y0:y1, x0:x1] = col
            self.drawn[c.box] = (c.grid, c.cand)
        return self.frame


def agreement(urban: np.ndarray, mask: np.ndarray) -> dict:
    """How well real built-up land reproduces the frame's white areas, pixel by pixel."""
    inter = float((urban & mask).sum())
    union = float((urban | mask).sum())
    return {
        "pixel_agreement": round(float((urban == mask).mean()), 4),
        "white_iou": round(inter / union, 4) if union else 1.0,
    }


def window_row(scenes: list[Scene], sets, cfg: GeoConfig, cell: Cell) -> dict:
    ws = sets[cell.grid]
    cx, cy, scale, rot, si = ws.meta[cell.cand]
    pw, ph = cell.box[2] - cell.box[0], cell.box[3] - cell.box[1]
    gw, gh = ws.ground_size(cell.cand, (pw, ph), cfg.gsd)
    sc = scenes[int(si)]
    return {
        "scene": sc.id,
        "date": sc.date,
        "centre_svy21_m": [round(float(cx), 1), round(float(cy), 1)],
        "rotation_deg": float(rot),
        "scale": float(scale),
        "ground_m": [round(gw, 1), round(gh, 1)],
        "grid": cell.grid,
        "cand": int(cell.cand),  # index in the window set, for --replay
    }


def config_record(cfg: GeoConfig) -> dict:
    d = asdict(cfg)
    d["scales"] = list(cfg.scales)
    return d


# -- drivers ---------------------------------------------------------------------------------------
def coverage_svy21():
    from . import boundary, geo

    areas = boundary.load_planning_areas(boundary.default_path())
    return geo.transform_geom(boundary.coverage_geometry(areas), geo.WGS84, geo.SVY21)


def prepare(scene_ids: list[str], cfg: GeoConfig, size: tuple[int, int], coverage=None):
    t0 = time.perf_counter()
    coverage = coverage if coverage is not None else coverage_svy21()
    scenes = [load_scene(s, cfg, coverage) for s in scene_ids]
    log.info("land cover ready for %d scenes (%.0fs)", len(scenes), time.perf_counter() - t0)
    return scenes, {g: build_set(scenes, g, size, cfg) for g in cfg.levels}


def _scene_rows(scenes: list[Scene]) -> list[dict]:
    return [{"scene": s.id, "date": s.date} for s in scenes]


def _manifest(scenes, sets, cfg, target: dict, output: dict, frames: list, windows: list) -> dict:
    return {
        "schema": MANIFEST_SCHEMA,
        "engine": GEO_VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "config": config_record(cfg),
        "scenes": _scene_rows(scenes),
        "window_sets": {
            str(g): {"cell_px": ws.cell_px, "candidates": len(ws)} for g, ws in sets.items()
        },
        "imagery_note": "Windows are resampled from Sentinel-2 L2A true colour as-is: no tone change, no overlay.",
        "target": target,
        "output": output,
        "windows": windows,
        "frames": frames,
    }


def _load_replay(paths: list[Path], frames_dir: Path, out: dict) -> tuple[int, int]:
    """Fill ``out`` with frame -> (cells, matcher metrics) from segment manifests; return start, count."""
    drop = {"pixel_agreement", "white_iou", "carried_over"}  # recomputed on replay
    for path in paths:
        m = json.loads(Path(path).read_text())
        rows = m["windows"]
        if any("cand" not in r for r in rows):
            raise ValueError(f"{path} has no window indices; re-render it with this version")
        for f in m["frames"]:
            cells = [Cell(tuple(c[:4]), rows[c[4]]["grid"], rows[c[4]]["cand"]) for c in f["cells"]]
            out[f["frame"]] = (cells, {k: v for k, v in f["metrics"].items() if k not in drop})
    nums = sorted(out)
    if nums != list(range(nums[0], nums[-1] + 1)):
        raise ValueError("replay segments leave a gap or overlap")
    record = json.loads((frames_dir / "frames.json").read_text())
    index = next(i for i, f in enumerate(record["frames"]) if f["frame"] == nums[0])
    return index, len(nums)


def _key(m: GeoMatcher, c: Cell) -> tuple[int, int]:
    return c.grid, m.boxes[c.grid].index(c.box)


def _fails_blocks(m: GeoMatcher, cells: list[Cell], ft: FrameTarget) -> bool:
    """Does any big cell show a window the block rule (``block_max``) would rule out?"""
    targets: dict = {}
    for c in cells:
        if c.grid >= m.cfg.block_grid:
            continue
        if c.grid not in targets:
            targets[c.grid] = grid_targets(ft, c.grid, m.sets[c.grid].desc)[0]
        key = _key(m, c)
        if not m._block_ok(key, np.array([c.cand]), targets[c.grid][key[1]])[0]:
            return True
    return False


def _seed(m: GeoMatcher, past: list[list[Cell]]) -> None:
    """Put a fresh matcher in the state it would have after showing ``past`` (oldest first):
    the last frame's cells and their ground, hop history and split flags."""
    hist: dict = {}
    for cells in past[-m.cfg.hop_memory :]:
        shown = {_key(m, c): c.cand for c in cells}
        hist = {k: (hist.get(k, []) + [v])[-m.cfg.hop_memory :] for k, v in shown.items()}
    m.history = hist
    for c in past[-1]:
        key = _key(m, c)
        m.cells[key] = cell = Cell(c.box, c.grid, c.cand)
        m.occ.add(key, *m._disc(cell))
        x, y = c.box[:2]
        for g in m.levels[: m.levels.index(c.grid)]:  # every coarser cell above it was split
            i = next(j for j, b in enumerate(m.boxes[g]) if b[0] <= x < b[2] and b[1] <= y < b[3])
            m.split[(g, i)] = True
    m.frame = len(past)


def patch_runs(make_matcher, target, old: list[list[Cell]], *, join: int = 3,
               max_extend: int = 60, done: dict | None = None, on_run=None):  # fmt: skip
    """Re-match only the frames of ``old`` (cells per frame) that break the current block rule.

    Failing frames, with gaps of at most ``join`` frames between them, form runs. Each run is
    matched by a fresh matcher seeded with the frames before it (as finally shown), and runs on
    past its end until its last frame shares no window, cell for cell, with the next kept frame
    (no carry-over at the join). ``target(k)`` gives frame ``k``'s FrameTarget. ``done``: frames
    already re-matched by an interrupted call (frame -> (cells, metrics)), kept as they are.
    Returns (frame -> (cells, metrics) for the re-matched frames, stats).
    """
    n = len(old)
    probe = make_matcher()
    bad = [k for k in range(n) if _fails_blocks(probe, old[k], target(k))]
    runs: list[list[int]] = []
    for k in bad:
        if runs and k - runs[-1][1] <= join + 1:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    new: dict = dict(done or {})

    def final(k: int) -> list[Cell]:
        return new[k][0] if k in new else old[k]

    stats = {"failed": len(bad), "runs": len(runs), "extended": 0}
    r = 0
    while r < len(runs):
        a, b = runs[r]
        if all(k in new for k in range(a, b + 1)):  # finished before an interruption
            r += 1
            continue
        m = make_matcher()
        if a:
            _seed(m, [final(k) for k in range(max(0, a - m.cfg.hop_memory), a)])
        k = a
        while True:
            joins = k >= b and k + 1 < n and not (r + 1 < len(runs) and runs[r + 1][0] <= k + 1)
            # the frame before a kept one: rule out, cell by cell, the windows that one shows
            m.avoid = {_key(m, c): c.cand for c in old[k + 1]} if joins else {}
            res = m.step(target(k))
            new[k] = (res.cells, res.metrics)
            if k < b:
                k += 1
                continue
            if r + 1 < len(runs) and runs[r + 1][0] <= k + 1:  # reached the next run: merge
                r += 1
                b = runs[r][1]
                k += 1
                continue
            shown = {(c.box, c.grid, c.cand) for c in res.cells}
            if k + 1 >= n or not shown & {(c.box, c.grid, c.cand) for c in old[k + 1]}:
                break
            if k + 1 - runs[r][1] > max_extend:
                raise RuntimeError(f"run ending at frame {runs[r][1]} would not join")
            stats["extended"] += 1
            b = k = k + 1
        if on_run:
            on_run(new, k)
        r += 1
    stats["rematched"] = len(new)
    return new, stats


def patch_geomosaic(scene_ids: list[str], frames_dir: Path, manifest: Path, out: Path,
                    cfg: GeoConfig | None = None) -> dict:  # fmt: skip
    """Write a replay manifest (for ``--replay``): ``manifest``'s frames, with those whose big
    tiles break the block rule re-matched by ``patch_runs``. ``cfg`` defaults to the manifest's
    own settings plus this version's defaults for settings it predates (the block rule).
    Resumes from ``out`` if it holds an interrupted patch of the same manifest."""
    old_m = json.loads(manifest.read_text())
    if cfg is None:
        names = {f.name for f in fields(GeoConfig)}
        cfg = GeoConfig(**{k: tuple(v) if isinstance(v, list) else v
                           for k, v in old_m["config"].items() if k in names})  # fmt: skip
    rows = old_m["windows"]
    old_frames = old_m["frames"]
    old = [[Cell(tuple(c[:4]), rows[c[4]]["grid"], rows[c[4]]["cand"]) for c in f["cells"]]
           for f in old_frames]  # fmt: skip
    record = json.loads((frames_dir / "frames.json").read_text())
    files = {f["frame"]: f["file"] for f in record["frames"]}
    nums = [f["frame"] for f in old_frames]
    size = tuple(old_m["output"]["size"])
    scenes, sets = prepare(scene_ids, cfg, size, coverage_svy21())

    def target(k: int) -> FrameTarget:
        return extract(Image.open(frames_dir / files[nums[k]]), size)

    def write(new: dict, through: int | None) -> None:
        table = _WindowTable(scenes, sets, cfg)
        frames = []
        for k, f in enumerate(old_frames):
            cells, metrics = new[k] if k in new else (old[k], f["metrics"])
            frames.append({"frame": f["frame"], "cells": [[*c.box, table.ref(c)] for c in cells],
                           "metrics": metrics})  # fmt: skip
        doc = {
            "source": manifest.name,
            "patched": sorted(nums[k] for k in new),
            "done_through": through,
            "config": config_record(cfg),
            "output": old_m["output"],
            "windows": table.rows,
            "frames": frames,
        }  # fmt: skip (patchable again)
        out.write_text(json.dumps(doc, separators=(",", ":")))

    done = {}
    if out.exists():
        prev = json.loads(out.read_text())
        if prev.get("source") == manifest.name and prev.get("done_through") is not None:
            prow = prev["windows"]
            at = {n: k for k, n in enumerate(nums)}
            patched = set(prev["patched"])
            for f in prev["frames"]:
                k = at[f["frame"]]
                if f["frame"] in patched and k <= at[prev["done_through"]]:
                    cells = [Cell(tuple(c[:4]), prow[c[4]]["grid"], prow[c[4]]["cand"])
                             for c in f["cells"]]  # fmt: skip
                    done[k] = (cells, f["metrics"])
            log.info("resuming: %d frames already re-matched", len(done))
    t0 = time.perf_counter()

    def on_run(new: dict, k: int) -> None:
        write(new, nums[k])
        log.info("patched through frame %d: %d frames re-matched (%.0fs)", nums[k], len(new),
                 time.perf_counter() - t0)  # fmt: skip

    new, stats = patch_runs(lambda: GeoMatcher(scenes, sets, cfg, size), target, old,
                            done=done, on_run=on_run)  # fmt: skip
    write(new, None)
    stats["patch_s"] = round(time.perf_counter() - t0, 1)
    log.info("patch written: %s %s", out.name, stats)
    return stats


class _WindowTable:
    def __init__(self, scenes, sets, cfg, namer=None):
        self.scenes, self.sets, self.cfg, self.namer = scenes, sets, cfg, namer
        self.index: dict = {}
        self.rows: list[dict] = []

    def ref(self, cell: Cell) -> int:
        key = (cell.grid, cell.cand, cell.box[2] - cell.box[0], cell.box[3] - cell.box[1])
        if key not in self.index:
            self.index[key] = len(self.rows)
            row = window_row(self.scenes, self.sets, self.cfg, cell)
            if self.namer is not None:
                row["place"] = self.namer.name(*row["centre_svy21_m"])
            self.rows.append(row)
        return self.index[key]


def render_stills(
    scene_ids, frames_dir: Path, frame_numbers: list[int], out_dir: Path, cfg: GeoConfig, tag: str
) -> list[dict]:
    """One still per frame number: ``geo_<tag>_<frame>.jpg`` plus a source | land cover | satellite strip."""
    src = Image.open(frames_dir / f"frame_{frame_numbers[0]:06d}.png")
    size = output_size(src.size, cfg.height)
    scenes, sets = prepare(scene_ids, cfg, size)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for fr in frame_numbers:
        ft = extract(Image.open(frames_dir / f"frame_{fr:06d}.png"), size)
        res = GeoMatcher(scenes, sets, cfg, size).step(ft)
        comp = GeoCompositor(scenes, sets, cfg, size)
        frame = comp.render(res.cells, cover=True)
        metrics = {**res.metrics, **agreement(comp.urban, ft.mask)}
        stem = out_dir / f"geo_{tag}_{fr}"
        Image.fromarray(frame).save(stem.with_suffix(".jpg"), quality=90)
        W, H = size
        strip = Image.new("RGB", (W // 2 * 3, H // 2))
        for k, im in enumerate((ft.canvas, Image.fromarray(comp.cover), Image.fromarray(frame))):
            strip.paste(im.resize((W // 2, H // 2)), (k * W // 2, 0))
        strip.save(stem.with_name(stem.name + "_strip.jpg"), quality=88)
        table = _WindowTable(scenes, sets, cfg)
        cells = [[*c.box, table.ref(c)] for c in res.cells]
        m = _manifest(
            scenes, sets, cfg,
            {"frames_dir": frames_dir.name, "frame": fr, "source_size": list(src.size)},
            {"file_name": stem.with_suffix(".jpg").name, "size": list(size)},
            [{"frame": fr, "cells": cells, "metrics": metrics}],
            table.rows,
        )  # fmt: skip
        stem.with_name(stem.name + ".manifest.json").write_text(json.dumps(m, indent=1))
        log.info("still %d: %s", fr, metrics)
        results.append({"frame": fr, "file": str(stem.with_suffix(".jpg")), **metrics})
    return results


def render_geomosaic(
    scene_ids: list[str],
    frames_dir: Path,
    output: Path,
    cfg: GeoConfig,
    *,
    start: int = 0,
    count: int | None = None,
    audio: Path | None = None,
    comparison: bool = True,
    monitor: bool = True,
    crf: int = 18,
    replay: list[Path] | None = None,
) -> dict:
    """Match and render frames ``start``..``start+count`` to ``output`` (mp4) + manifest + poster.

    With ``monitor``, also writes ``<stem>.monitor.mp4``: labelled mosaic plus the data and map
    panel (see ``monitor.py``), with the same audio.

    With ``replay`` (manifests of consecutive segments, rendered in parallel), the windows are
    read from them instead of matched, and ``start``/``count`` cover their frames. This joins
    segments into one video with continuous audio, monitor state and window table.
    """
    from . import video
    from .animation import _frame_list, eval_fraction
    from .monitor import FrameInfo, Monitor, PlaceNamer, panel_width

    saved: dict[int, tuple[list[Cell], dict]] = {}
    if replay:
        start, count = _load_replay(replay, frames_dir, saved)
    record, frames = _frame_list(frames_dir, start, count)
    fps = record["output_fps"]
    src = Image.open(frames_dir / frames[0]["file"])
    size = output_size(src.size, cfg.height)
    coverage = coverage_svy21()
    scenes, sets = prepare(scene_ids, cfg, size, coverage)
    matcher = None if replay else GeoMatcher(scenes, sets, cfg, size)
    comp = GeoCompositor(scenes, sets, cfg, size)
    namer = PlaceNamer()
    table = _WindowTable(scenes, sets, cfg, namer)
    mon = Monitor(scenes, sets, cfg, namer, coverage) if monitor else None
    stem = output.with_suffix("")
    t_start = frames[0]["timestamp_ms"] / 1000
    t_dur = len(frames) / eval_fraction(fps)
    enc = video.open_encoder(
        output, size, fps, audio=audio, audio_start_s=t_start, audio_duration_s=t_dur, crf=crf,
    )  # fmt: skip
    menc = None
    if mon:
        menc = video.open_encoder(
            stem.with_name(stem.name + ".monitor.mp4"), (size[0] + panel_width(size[1]), size[1]), fps,
            audio=audio, audio_start_s=t_start, audio_duration_s=t_dur, crf=crf,
        )  # fmt: skip
    out_frames = []
    prev_boxes: dict = {}
    t_all = time.perf_counter()
    try:
        for k, fr in enumerate(frames):
            ft = extract(Image.open(frames_dir / fr["file"]), size)
            if replay:
                cells, kept = saved[fr["frame"]]
                res = StepResult(cells, [], kept)
            else:
                res = matcher.step(ft)
            img = comp.render(res.cells, cover=mon is not None)
            enc.stdin.write(img.tobytes())
            metrics = {**res.metrics, **agreement(comp.urban, ft.mask)}
            now_boxes = {c.box: (c.grid, c.cand) for c in res.cells}
            metrics["carried_over"] = sum(1 for b, w in now_boxes.items() if prev_boxes.get(b) == w)
            prev_boxes = now_boxes
            refs = [table.ref(c) for c in res.cells]
            if mon:
                fi = FrameInfo(
                    fr["frame"], len(record["frames"]), fr["timestamp_ms"], ft.canvas, ft.mask,
                    comp.urban, res.cells, metrics, len(table.rows), comp.cover,
                )  # fmt: skip
                mimg = mon.compose(img, fi)
                menc.stdin.write(mimg.tobytes())
            if k == len(frames) // 2:
                Image.fromarray(img).save(output.with_suffix(".poster.jpg"), quality=88)
                if mon:
                    mimg.save(stem.with_name(stem.name + ".monitor.jpg"), quality=90)
            out_frames.append(
                {
                    "frame": fr["frame"],
                    "timestamp_ms": fr["timestamp_ms"],
                    "source_frame_sha256": fr["sha256"],
                    "colours": [list(c) for c in ft.colours],
                    "cells": [[*c.box, r] for c, r in zip(res.cells, refs, strict=True)],
                    "metrics": metrics,
                }
            )
            if k % 25 == 0 or k == len(frames) - 1:
                log.info("frame %d/%d (src %d): %s", k + 1, len(frames), fr["frame"], metrics)
    finally:
        video.close_encoder(enc)
        if menc:
            video.close_encoder(menc)
    summary = {
        "frames": len(out_frames),
        "distinct_windows": len(table.rows),
        "render_s": round(time.perf_counter() - t_all, 1),
    }
    for key in (
        "pixel_agreement",
        "white_iou",
        "tiles",
        "big_tiles",
        "rematched_cells",
        "window_changes",
        "match_s",
        "carried_over",
    ):
        summary[f"mean_{key}"] = round(float(np.mean([f["metrics"][key] for f in out_frames])), 4)
    m = _manifest(
        scenes, sets, cfg,
        {
            "frames_dir": frames_dir.name, "source_file": record["source_file"],
            "source_sha256": record["source_sha256"], "fps": fps,
            "first_frame": frames[0]["frame"], "frame_count": len(frames),
            "source_size": list(src.size),
        },
        {"file_name": output.name, "size": list(size), "crf": crf, "audio": audio.name if audio else None},
        out_frames,
        table.rows,
    )  # fmt: skip
    m["summary"] = summary
    stem.with_name(stem.name + ".manifest.json").write_text(json.dumps(m, separators=(",", ":")))
    if comparison:
        half = (2 * round(540 * size[0] / size[1] / 2), 540)
        video.comparison_video(
            output, frames_dir, frames[0]["frame"], fps,
            stem.with_name(stem.name + ".comparison.mp4"), half=half,
        )  # fmt: skip
    log.info("geomosaic written: %s %s", output.name, summary)
    return m
