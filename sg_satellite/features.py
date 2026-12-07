"""Luminance feature extraction, shared by satellite tiles and target-frame cells.

Every image region (a tile or a target cell) is reduced to an analysis patch of PATCH pixels
(area-averaged), and the same vectorised function computes its features, so tiles and cells
are directly comparable. Every feature is scaled to [0, 1] (see FEATURE_DOCS) so that matching
weights are interpretable.
"""

from __future__ import annotations

import numpy as np
from PIL import Image

FEATURE_VERSION = "lum-v1"
PATCH = (32, 18)  # analysis patch (width, height): 16:9
LAYOUT = (4, 3)  # block-mean layout grid (cols, rows)
HIST_BINS = 8
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)  # Rec. 709 luma of 8-bit RGB
EDGE_THRESHOLD = 0.08  # gradient magnitude (luma units / px) counted as an edge
TEXTURE_SCALE = 0.1  # high-pass std mapped to 1.0

N_LAYOUT = LAYOUT[0] * LAYOUT[1]
FEATURE_NAMES = (
    ["mean_luminance", "contrast", "edge_density", "texture_score"]
    + [f"layout_{i}" for i in range(N_LAYOUT)]
    + [f"hist_{i}" for i in range(HIST_BINS)]
)
SL_MEAN, SL_CONTRAST, SL_EDGE, SL_TEXTURE = 0, 1, 2, 3
SL_LAYOUT = slice(4, 4 + N_LAYOUT)
SL_HIST = slice(4 + N_LAYOUT, 4 + N_LAYOUT + HIST_BINS)

FEATURE_DOCS = {
    "mean_luminance": "mean Rec.709 luma of the patch, 0 = black, 1 = white",
    "contrast": "luma standard deviation x 2 (0.5 std -> 1.0), clipped to [0, 1]",
    "edge_density": f"fraction of pixels with gradient magnitude > {EDGE_THRESHOLD}",
    "texture_score": f"std of (patch - 3x3 box blur) / {TEXTURE_SCALE}, clipped to [0, 1]",
    "layout_*": f"{LAYOUT[0]}x{LAYOUT[1]} block means of luma, row-major from top-left",
    "hist_*": f"{HIST_BINS}-bin luma histogram, sums to 1",
}


def luma(rgb: np.ndarray) -> np.ndarray:
    """(..., 3) uint8 or float RGB -> float32 luma in [0, 1]."""
    arr = rgb.astype(np.float32)
    if rgb.dtype == np.uint8:
        arr /= 255.0
    return arr @ LUMA


def to_patch(lum: np.ndarray, size: tuple[int, int] = PATCH) -> np.ndarray:
    """Area-average a 2-D luma array to ``size`` (w, h)."""
    img = Image.fromarray(lum.astype(np.float32), mode="F")
    return np.asarray(img.resize(size, Image.Resampling.BOX), dtype=np.float32)


def _box3(p: np.ndarray) -> np.ndarray:
    padded = np.pad(p, ((0, 0), (1, 1), (1, 1)), mode="edge")
    acc = np.zeros_like(p)
    for dy in range(3):
        for dx in range(3):
            acc += padded[:, dy : dy + p.shape[1], dx : dx + p.shape[2]]
    return acc / 9.0


def features_from_patches(patches: np.ndarray) -> np.ndarray:
    """(N, h, w) float luma patches -> (N, len(FEATURE_NAMES)) float32 features."""
    p = np.asarray(patches, dtype=np.float32)
    if p.ndim == 2:
        p = p[None]
    n, h, w = p.shape
    out = np.zeros((n, len(FEATURE_NAMES)), dtype=np.float32)
    flat = p.reshape(n, -1)
    out[:, SL_MEAN] = flat.mean(axis=1)
    out[:, SL_CONTRAST] = np.clip(flat.std(axis=1) * 2.0, 0, 1)

    gx = np.zeros_like(p)
    gy = np.zeros_like(p)
    gx[:, :, 1:-1] = (p[:, :, 2:] - p[:, :, :-2]) / 2.0
    gy[:, 1:-1, :] = (p[:, 2:, :] - p[:, :-2, :]) / 2.0
    mag = np.sqrt(gx**2 + gy**2)[:, 1:-1, 1:-1]
    out[:, SL_EDGE] = (mag > EDGE_THRESHOLD).reshape(n, -1).mean(axis=1)

    hp = (p - _box3(p)).reshape(n, -1)
    out[:, SL_TEXTURE] = np.clip(hp.std(axis=1) / TEXTURE_SCALE, 0, 1)

    lc, lr = LAYOUT
    # block means: split rows/cols as evenly as possible
    rows = np.array_split(np.arange(h), lr)
    cols = np.array_split(np.arange(w), lc)
    k = 0
    for r in rows:
        for c in cols:
            out[:, SL_LAYOUT.start + k] = p[:, r[0] : r[-1] + 1, c[0] : c[-1] + 1].mean(axis=(1, 2))
            k += 1

    bins = np.clip((flat * HIST_BINS).astype(np.int64), 0, HIST_BINS - 1)
    for b in range(HIST_BINS):
        out[:, SL_HIST.start + b] = (bins == b).mean(axis=1)
    return out


def rgb_features(rgb: np.ndarray) -> np.ndarray:
    """Mean RGB in [0, 1] (for the optional colour mode)."""
    return (rgb.reshape(-1, 3).astype(np.float32).mean(axis=0) / 255.0).astype(np.float32)
