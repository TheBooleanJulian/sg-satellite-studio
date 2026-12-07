"""Target framing, grid geometry, mosaic composition and contact sheets (spec sections 9, 11)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw

from . import features as F

FIT_MODES = ("pad", "crop", "stretch")
RENDER_MODES = ("colour", "grayscale")


@dataclass(frozen=True)
class Grid:
    cols: int
    rows: int
    width: int
    height: int

    def boxes(self) -> list[tuple[int, int, int, int]]:
        """Cell boxes (x0, y0, x1, y1), row-major. Edges are rounded so cells tile exactly."""
        xs = [round(i * self.width / self.cols) for i in range(self.cols + 1)]
        ys = [round(j * self.height / self.rows) for j in range(self.rows + 1)]
        return [
            (xs[i], ys[j], xs[i + 1], ys[j + 1]) for j in range(self.rows) for i in range(self.cols)
        ]

    @property
    def cell_aspect(self) -> float:
        return (self.width / self.cols) / (self.height / self.rows)


def parse_pair(text: str) -> tuple[int, int]:
    a, b = text.lower().split("x")
    return int(a), int(b)


def fit_to_canvas(img: Image.Image, size: tuple[int, int], fit: str = "pad") -> Image.Image:
    """Make the target ``size`` explicitly: pad (letterbox), centre-crop, or stretch."""
    if fit not in FIT_MODES:
        raise ValueError(f"fit must be one of {FIT_MODES}")
    img = img.convert("RGB")
    W, H = size
    if fit == "stretch":
        return img.resize(size, Image.Resampling.LANCZOS)
    scale = (min if fit == "pad" else max)(W / img.width, H / img.height)
    nw, nh = max(1, round(img.width * scale)), max(1, round(img.height * scale))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", size, (0, 0, 0))
    canvas.paste(resized, ((W - nw) // 2, (H - nh) // 2))
    return canvas


def cell_patches(canvas: Image.Image, grid: Grid) -> np.ndarray:
    """(C, h, w) luma analysis patches for every cell, row-major."""
    lum = F.luma(np.asarray(canvas.convert("RGB")))
    return np.stack([F.to_patch(lum[y0:y1, x0:x1]) for x0, y0, x1, y1 in grid.boxes()])


def _crop_to_aspect(img: Image.Image, aspect: float) -> Image.Image:
    w, h = img.size
    if abs(w / h - aspect) < 1e-3:
        return img
    if w / h > aspect:
        nw = round(h * aspect)
        x = (w - nw) // 2
        return img.crop((x, 0, x + nw, h))
    nh = round(w / aspect)
    y = (h - nh) // 2
    return img.crop((0, y, w, y + nh))


class TileCache:
    """Decodes each tile image once and caches it (matching never decodes images)."""

    def __init__(self, library):
        self.library = library
        self._cache: dict[int, Image.Image] = {}

    def get(self, i: int) -> Image.Image:
        if i not in self._cache:
            self._cache[i] = self.library.tile_image(i)
        return self._cache[i]


def compose(
    cache: TileCache,
    tile_idx: np.ndarray,
    grid: Grid,
    *,
    target_lum: np.ndarray | None = None,
    lum_correction: float = 0.0,
    max_shift: float = 0.15,
    render_mode: str = "colour",
) -> Image.Image:
    """Paste assigned tiles into the grid.

    ``render_mode`` "grayscale" desaturates the (real) tile imagery for display; it is recorded
    in the manifest and never changes which tiles are chosen.

    ``lum_correction`` (0..1) shifts each tile's brightness a fraction of the way towards the
    target cell's (mapped) mean luma, capped at ``max_shift``. 0 disables it (the default).
    """
    out = Image.new("RGB", (grid.width, grid.height))
    lib_feats = cache.library.features
    for c, (x0, y0, x1, y1) in enumerate(grid.boxes()):
        i = int(tile_idx[c])
        tile = _crop_to_aspect(cache.get(i), (x1 - x0) / (y1 - y0))
        tile = tile.resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS)
        if lum_correction and target_lum is not None:
            delta = lum_correction * (float(target_lum[c]) - float(lib_feats[i, F.SL_MEAN]))
            delta = float(np.clip(delta, -max_shift, max_shift))
            arr = np.asarray(tile, np.float32) + delta * 255.0
            tile = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
        if render_mode == "grayscale":
            tile = tile.convert("L").convert("RGB")
        out.paste(tile, (x0, y0))
    return out


def contact_sheet(
    cache: TileCache, indices: list[int], *, cols: int = 16, thumb: tuple[int, int] = (160, 90)
) -> Image.Image:
    """Grid of source tiles with their id, centroid and acquisition date."""
    lib = cache.library
    label_h = 30
    rows = max(1, -(-len(indices) // cols))
    sheet = Image.new("RGB", (cols * thumb[0], rows * (thumb[1] + label_h)), (12, 14, 26))
    draw = ImageDraw.Draw(sheet)
    for k, i in enumerate(indices):
        t = lib.tiles[i]
        src = lib.sources[t["source_id"]]
        x, y = (k % cols) * thumb[0], (k // cols) * (thumb[1] + label_h)
        sheet.paste(cache.get(i).resize(thumb, Image.Resampling.LANCZOS), (x, y))
        variant = ""
        if t.get("zoom", 1.0) != 1.0 or t.get("rotation_deg", 0.0) != 0.0:
            variant = f"  z{t['zoom']:g} r{t['rotation_deg']:g}"
        draw.text((x + 3, y + thumb[1] + 2), t["id"][:8] + variant, fill=(0, 229, 255))
        draw.text(
            (x + 3, y + thumb[1] + 15),
            f"{t['centroid_lat']:.4f},{t['centroid_lon']:.4f} {(src['acquisition_date'] or '')[:10]}",
            fill=(220, 224, 240),
        )
    return sheet
