"""Synthetic TARGET images/animations for tests and benchmarks.

These are drawings to be reconstructed (the "animation" side), never satellite imagery. They
stand in for Bad Apple!!, which is copyrighted and is supplied by the user locally.
"""

from __future__ import annotations

import math

from PIL import Image, ImageDraw


def silhouette_card(size: tuple[int, int] = (960, 720), invert: bool = False) -> Image.Image:
    """High-contrast black/white test card: a figure, an apple and a luminance ramp."""
    W, H = size
    bg, fg = (255, 255, 255), (0, 0, 0)
    if invert:
        bg, fg = fg, bg
    img = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(img)
    s = H / 720
    # apple
    cx, cy, r = W * 0.68, H * 0.52, 190 * s
    d.ellipse((cx - r, cy - r * 0.95, cx + r * 0.05, cy + r), fill=fg)
    d.ellipse((cx - r * 0.05, cy - r * 0.95, cx + r, cy + r), fill=fg)
    d.polygon(
        [
            (cx - 8 * s, cy - r * 0.9),
            (cx + 20 * s, cy - r * 1.35),
            (cx + 32 * s, cy - r * 1.3),
            (cx + 8 * s, cy - r * 0.85),
        ],
        fill=fg,
    )
    d.ellipse((cx + 30 * s, cy - r * 1.4, cx + 130 * s, cy - r * 1.05), fill=fg)
    # figure
    fx = W * 0.25
    d.ellipse((fx - 60 * s, 110 * s, fx + 60 * s, 230 * s), fill=fg)
    d.polygon(
        [
            (fx - 40 * s, 240 * s),
            (fx + 40 * s, 240 * s),
            (fx + 130 * s, 600 * s),
            (fx - 130 * s, 600 * s),
        ],
        fill=fg,
    )
    d.line([(fx - 30 * s, 300 * s), (fx - 170 * s, 180 * s)], fill=fg, width=int(28 * s))
    d.line([(fx + 30 * s, 300 * s), (fx + 160 * s, 420 * s)], fill=fg, width=int(28 * s))
    # luminance ramp along the bottom
    for i in range(W):
        v = round(255 * i / (W - 1))
        d.line([(i, H - 60 * s), (i, H)], fill=(v, v, v))
    return img


def moving_silhouette_frames(n: int, size: tuple[int, int] = (480, 360)):
    """Yield ``n`` frames of a black disc and bar moving over white (deterministic)."""
    W, H = size
    for k in range(n):
        t = k / max(1, n - 1)
        img = Image.new("RGB", size, (255, 255, 255))
        d = ImageDraw.Draw(img)
        x = W * (0.15 + 0.7 * t)
        y = H * (0.5 + 0.25 * math.sin(2 * math.pi * t))
        r = H * 0.22
        d.ellipse((x - r, y - r, x + r, y + r), fill=(0, 0, 0))
        bx = W * (0.85 - 0.7 * t)
        d.rectangle((bx - W * 0.04, 0, bx + W * 0.04, H), fill=(0, 0, 0))
        yield img
