"""Data and map monitors for geomosaic videos (Julian Unified UI).

The monitor frame is the mosaic (left, source aspect) plus a 480 px panel: frame counter and
time, the original beside the land cover the windows actually show, match score, a Singapore map
with this frame's windows and every place used so far, a featured window (place name,
coordinates, capture date, view width, rotation, zoom, source and cloud) with a local map, the
frame's dates and window counts, and the credits.

Tiles carry their place name (URA planning area) as a faint label in the corner. Labels and
panel are drawn on top of the imagery; the imagery itself is never changed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy.ndimage import map_coordinates

from . import boundary, geo
from .geomosaic import drifted_centre
from .library import footprint_corners

FONTS = Path(__file__).parent / "assets" / "fonts"
PANEL_W = 480
PAD = 18

# Unified UI, dark (tbj-brand tokens)
BG = (5, 6, 13)
SURFACE = (11, 14, 26)
RAISED = (18, 22, 41)
LINE = (38, 45, 82)
LINE_STRONG = (99, 112, 182)
INK = (232, 236, 255)
MUTED = (156, 165, 212)
FAINT = (128, 137, 189)
CYAN = (0, 229, 255)
CYAN_INK = (25, 230, 255)
MAGENTA = (255, 43, 214)
MAGENTA_INK = (255, 107, 226)

# land-cover classes as drawn in the thumbnail (same colours as geomosaic.COVER_COLOURS)
COVER_LEGEND = (
    ("vegetation", (20, 90, 40)),
    ("built-up", (235, 235, 235)),
    ("dark water", (30, 80, 80)),
    ("bright water", (40, 80, 160)),
    ("bare ground", (220, 190, 120)),
)
FEATURE_MEMORY = 15  # frames before a featured planning area may be featured again

CREDITS = (
    "Imagery: contains modified Copernicus Sentinel data {years} (ESA; Earth Search, AWS)",
    "Place names, map: URA Master Plan 2019 planning areas, data.gov.sg (SODL v1.0)",
    "Bad Apple!! shadow-art PV: Anira · music: Alstroemeria Records (vo. nomico)",
    "Original theme: ZUN / Team Shanghai Alice · non-commercial fan study",
)


def font(kind: str, size: int, weight: str | None = None) -> ImageFont.FreeTypeFont:
    path = {
        "display": FONTS / "ChakraPetch-SemiBold.ttf",
        "display-bold": FONTS / "ChakraPetch-Bold.ttf",
        "sans": FONTS / "IBMPlexSans[wdth,wght].ttf",
        "mono": FONTS / "JetBrainsMono[wght].ttf",
    }[kind]
    f = ImageFont.truetype(str(path), size)
    if weight:
        f.set_variation_by_name(weight)
    return f


class PlaceNamer:
    """Planning-area name of a ground point (SVY21); offshore points name the nearest area."""

    def __init__(self, areas: list[boundary.PlanningArea] | None = None):
        areas = areas if areas is not None else boundary.load_planning_areas()
        self.names = [_title(a.name) for a in areas]
        self.regions = [_title(a.region) for a in areas]
        self.geoms = [geo.transform_geom(a.geometry, geo.WGS84, geo.SVY21) for a in areas]
        self.tree = shapely.STRtree(self.geoms)

    def lookup(self, x: float, y: float) -> tuple[str, str]:
        pt = shapely.Point(x, y)
        hit = self.tree.query(pt, predicate="intersects")
        if len(hit):
            i = int(min(hit))
            return self.names[i], self.regions[i]
        i = int(self.tree.nearest(pt))
        return f"Off {self.names[i]}", "Sea"

    def name(self, x: float, y: float) -> str:
        return self.lookup(x, y)[0]


def _title(text: str) -> str:
    small = {"Of", "And"}
    words = [w.capitalize() for w in str(text).replace("-", " - ").split()]
    return " ".join(w.lower() if w in small and i else w for i, w in enumerate(words)).replace(
        " - ", "-"
    )


def label_tiles(
    frame: np.ndarray, labels: list[tuple[tuple[int, int, int, int], str]]
) -> Image.Image:
    """Faint place names in the top-left corner of each tile."""
    img = Image.fromarray(frame).convert("RGBA")
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    fonts = {}
    for (x0, y0, x1, _), text in labels:
        size = 12 if x1 - x0 >= 150 else 10
        f = fonts.setdefault(size, font("sans", size, "Medium"))
        text = _fit(d, text, f, x1 - x0 - 8)
        d.text((x0 + 5, y0 + 3), text, font=f, fill=(0, 0, 0, 70))  # soft shadow
        d.text((x0 + 4, y0 + 2), text, font=f, fill=(255, 255, 255, 115))
    return Image.alpha_composite(img, layer).convert("RGB")


def _fit(d: ImageDraw.ImageDraw, text: str, f, width: int) -> str:
    if d.textlength(text, font=f) <= width:
        return text
    while len(text) > 3 and d.textlength(text + "…", font=f) > width:
        text = text[:-1]
    return text.rstrip() + "…"


@dataclass
class FrameInfo:
    frame: int
    total: int
    timestamp_ms: int
    canvas: Image.Image  # source frame on the output canvas
    mask: np.ndarray  # source white mask
    urban: np.ndarray  # built-up pixels of the render
    cells: list  # geomosaic.Cell
    metrics: dict
    places_so_far: int
    cover: np.ndarray | None = None  # land-cover class colours of the render (H, W, 3)


class Monitor:
    """Draws the panel; keeps the running heat map of every window used so far."""

    MAP_BOX = (PAD, 344, PANEL_W - PAD, 600)

    def __init__(self, scenes, sets, cfg, namer: PlaceNamer, coverage_svy21):
        self.scenes, self.sets, self.cfg, self.namer = scenes, sets, cfg, namer
        years = sorted({s.date[:4] for s in scenes})
        span = f"{years[0]}–{years[-1]}" if len(years) > 1 else years[0]
        self.credits = [c.format(years=span) for c in CREDITS]
        self.f = {
            "title": font("display-bold", 21),
            "label": font("display", 11),
            "big": font("display-bold", 30),
            "name": font("display-bold", 23),
            "mono": font("mono", 13, "Regular"),
            "mono_s": font("mono", 11, "Regular"),
            "mono_l": font("mono", 15, "Medium"),
            "sans_s": font("sans", 12, "Regular"),
            "tiny": font("sans", 9, "Regular"),
        }
        self._init_map(coverage_svy21)
        self.recent: list[str] = []  # planning areas featured in the last frames

    # -- map -----------------------------------------------------------------------------------
    def _init_map(self, cov) -> None:
        x0, y0, x1, y1 = self.MAP_BOX
        minx, miny, maxx, maxy = cov.bounds
        m = 800.0
        minx, miny, maxx, maxy = minx - m, miny - m, maxx + m, maxy + m
        s = min((x1 - x0) / (maxx - minx), (y1 - y0) / (maxy - miny))
        w, h = round((maxx - minx) * s), round((maxy - miny) * s)
        self.map_size = (w, h)
        self.map_origin = (x0 + ((x1 - x0) - w) // 2, y0 + ((y1 - y0) - h) // 2)
        self._to_px = lambda x, y: ((x - minx) * s, (maxy - y) * s)  # noqa: E731
        base = Image.new("RGB", (w, h), SURFACE)
        d = ImageDraw.Draw(base)
        geoms = getattr(cov, "geoms", [cov])
        for g in geoms:
            if g.geom_type != "Polygon":
                continue
            ext = [self._to_px(*c) for c in g.exterior.coords]
            d.polygon(ext, fill=RAISED, outline=LINE_STRONG)
            for ring in g.interiors:
                d.polygon([self._to_px(*c) for c in ring.coords], fill=SURFACE)
        self.map_base = base
        self.heat = np.zeros((h, w), np.float32)

    def _footprint(self, cell):
        ws = self.sets[cell.grid]
        cx, cy, scale, rot, si = ws.meta[cell.cand]
        pw, ph = cell.box[2] - cell.box[0], cell.box[3] - cell.box[1]
        gw, gh = pw * self.cfg.gsd / scale, ph * self.cfg.gsd / scale
        cx, cy = drifted_centre(cx, cy, rot, scale, cell.shift, self.cfg.gsd)
        return cx, cy, gw, gh, rot, scale, int(si)

    def featured(self, fi: FrameInfo, recent=()) -> int:
        """The window most worth a close look: a big one where the silhouette's edge runs through it.

        Score = size (big blocks over split ones) + how much of the silhouette's outline
        crosses it + how mixed its built-up land is (a window that is all forest or all town
        shows no edge) - its water share - a penalty if its planning area was featured in the
        last FEATURE_MEMORY frames. Lowest cost breaks ties.
        """
        cells = fi.cells
        area = np.array([(c.box[2] - c.box[0]) * (c.box[3] - c.box[1]) for c in cells], float)
        water = np.array(dict(COVER_LEGEND)["bright water"], np.uint8)
        scores = []
        for i, c in enumerate(cells):
            x0, y0, x1, y1 = c.box
            u = float(fi.urban[y0:y1, x0:x1].mean())
            m = float(fi.mask[y0:y1, x0:x1].mean())
            wet = 0.0
            if fi.cover is not None:
                wet = float((fi.cover[y0:y1, x0:x1] == water).all(-1).mean())
            name = self.namer.name(*self.sets[c.grid].meta[c.cand, :2])
            mix = 2 * min(m, 1 - m) + 2 * min(u, 1 - u)
            score = area[i] / area.max() + mix - wet - (0.8 if name in recent else 0)
            scores.append((-score, c.cost, c.box))
        return min(range(len(cells)), key=lambda i: scores[i])

    # -- panel ---------------------------------------------------------------------------------
    def panel(self, fi: FrameInfo, feat: int) -> Image.Image:
        p = Image.new("RGB", (PANEL_W, 1080), BG)
        d = ImageDraw.Draw(p)
        f = self.f
        d.line([(0, 0), (0, 1080)], fill=LINE, width=1)
        # header
        d.text((PAD, 16), "BAD APPLE!! / SINGAPORE", font=f["title"], fill=INK)
        counter = f"{fi.frame:05d} / {fi.total:05d}"
        d.text((PANEL_W - PAD, 14), counter, font=f["mono_l"], fill=INK, anchor="ra")
        t = fi.timestamp_ms / 1000
        d.text(
            (PANEL_W - PAD, 34),
            f"{int(t // 60):02d}:{t % 60:05.2f}",
            font=f["mono_s"],
            fill=MUTED,
            anchor="ra",
        )
        # original vs land cover
        tw, th = 216, 162
        self._label(d, PAD, 60, "ORIGINAL")
        self._label(d, PAD + tw + 12, 60, "LAND COVER SHOWN")
        orig = fi.canvas.convert("L").resize((tw, th), Image.Resampling.BOX).convert("RGB")
        if fi.cover is not None:  # the class of every pixel the windows show
            lc_img = Image.fromarray(fi.cover).resize((tw, th), Image.Resampling.BOX)
        else:  # built-up only
            lc_img = Image.fromarray((fi.urban * 235).astype(np.uint8)).convert("RGB")
            lc_img = lc_img.resize((tw, th), Image.Resampling.BOX)
        p.paste(orig, (PAD, 76))
        p.paste(lc_img, (PAD + tw + 12, 76))
        for x in (PAD, PAD + tw + 12):
            d.rectangle([x - 1, 75, x + tw, 76 + th], outline=LINE)
        lx = PAD
        for name, col in COVER_LEGEND:
            d.rectangle([lx, 243, lx + 6, 249], fill=col, outline=LINE)
            d.text((lx + 9, 240), name, font=f["tiny"], fill=MUTED)
            lx += 9 + d.textlength(name, font=f["tiny"]) + 9
        # match
        m = fi.metrics
        self._label(d, PAD, 252, "MATCH")
        d.text((PAD, 264), f"{m['pixel_agreement'] * 100:.1f}%", font=f["big"], fill=INK)
        bx0, bx1, by = 150, PANEL_W - PAD, 280
        d.rectangle([bx0, by, bx1, by + 8], fill=RAISED)
        fill_to = bx0 + round((bx1 - bx0) * m["pixel_agreement"])
        grad = np.linspace(0, 1, max(fill_to - bx0, 1))[None, :, None]
        bar = (np.array(CYAN) * (1 - grad) + np.array(MAGENTA) * grad).astype(np.uint8)
        p.paste(Image.fromarray(np.repeat(bar, 9, 0)), (bx0, by))
        d.text(
            (bx0, 296),
            f"pixels agreeing · white IoU {m['white_iou']:.3f}",
            font=f["mono_s"],
            fill=MUTED,
        )
        # map
        self._label(d, PAD, 324, "SINGAPORE · WHERE THIS FRAME COMES FROM")
        d.text(
            (PANEL_W - PAD, 323),
            f"{fi.places_so_far:,} places so far",
            font=f["mono_s"],
            fill=MUTED,
            anchor="ra",
        )
        p.paste(self._map(fi.cells, feat), self.map_origin)
        ly = self.map_origin[1] + self.map_size[1] + 6
        d.rectangle([PAD, ly + 3, PAD + 8, ly + 11], outline=CYAN_INK)
        d.text((PAD + 13, ly), "this frame", font=f["tiny"], fill=MUTED)
        d.rectangle([PAD + 80, ly + 3, PAD + 88, ly + 11], outline=MAGENTA, width=2)
        d.text((PAD + 93, ly), "featured", font=f["tiny"], fill=MUTED)
        d.ellipse([PAD + 150, ly + 4, PAD + 157, ly + 11], fill=(20, 110, 130))
        d.text((PAD + 162, ly), "earlier frames", font=f["tiny"], fill=MUTED)
        # featured window
        cell = fi.cells[feat]
        cx, cy, gw, gh, rot, scale, si = self._footprint(cell)
        name, region = self.namer.lookup(cx, cy)
        sc = self.scenes[si]
        lon, lat = geo.transform_points(cx, cy, geo.SVY21, geo.WGS84)
        y = 628
        self._label(d, PAD, y, "FEATURED VIEW")
        d.text(
            (PAD, y + 13),
            _fit(d, name, f["name"], PANEL_W - 2 * PAD),
            font=f["name"],
            fill=MAGENTA_INK,
        )
        d.text(
            (PAD, y + 42),
            f"{region} · planning area" if region != "Sea" else "offshore",
            font=f["sans_s"],
            fill=MUTED,
        )
        cloud = sc.info.get("scene_cloud_pct")
        rows = [
            ("LATITUDE · LONGITUDE", f"{float(lat):.4f}° N  {float(lon):.4f}° E"),
            ("CAPTURED", sc.date),
            ("VIEW WIDTH · ROTATION", f"{gw / 1000:.2f} km · {rot:.1f}°"),
            ("ZOOM", f"{scale:.2f}× · {self.cfg.gsd / scale:.1f} m/px"),
            (
                "SOURCE · SCENE CLOUD",
                f"{sc.info.get('platform', 'sentinel-2').upper()} L2A · "
                + (f"{cloud:.1f}%" if cloud is not None else "n/a"),
            ),
        ]
        ry = y + 64
        for k, v in rows:
            d.text((PAD, ry), k, font=f["tiny"], fill=FAINT)
            d.text((PAD, ry + 11), v, font=f["mono"], fill=INK)
            ry += 31
        # local map
        lx, lyy, lw, lh = 262, y + 64, PANEL_W - PAD - 262, 150
        self._label(d, lx, lyy - 14, "LOCAL")
        p.paste(self._local(sc, cx, cy, gw, gh, rot, (lw, lh)), (lx, lyy))
        d.rectangle([lx - 1, lyy - 1, lx + lw, lyy + lh], outline=LINE)
        # this frame
        y = 868
        self._label(d, PAD, y, "IN THIS FRAME")
        big = m["big_tiles"]
        areas = {self.namer.name(*self.sets[c.grid].meta[c.cand, :2]) for c in fi.cells}
        d.text(
            (PAD, y + 13),
            f"{m['tiles']} windows ({big} big · {m['tiles'] - big} small) · {len(areas)} places",
            font=f["mono_s"],
            fill=INK,
        )
        counts: dict[str, int] = {}
        for c in fi.cells:
            dt = self.scenes[int(self.sets[c.grid].meta[c.cand, 4])].date
            counts[dt] = counts.get(dt, 0) + 1
        dx = PAD
        for dt in sorted(counts):
            txt = f"{dt} ×{counts[dt]}"
            d.text((dx, y + 29), txt, font=f["mono_s"], fill=MUTED)
            dx += d.textlength(txt, font=f["mono_s"]) + 12
        widths = [self._footprint(c)[2] / 1000 for c in fi.cells]
        d.text(
            (PAD, y + 45),
            f"views {min(widths):.2f}–{max(widths):.2f} km wide · "
            f"{len({round(self._footprint(c)[4]) for c in fi.cells})} rotations",
            font=f["mono_s"],
            fill=MUTED,
        )
        self._label(d, PAD, y + 70, "BUILT-UP VS SILHOUETTE WHITE")
        ub, wb = float(fi.urban.mean()), float(fi.mask.mean())
        for i, (name, v, col) in enumerate((("built-up", ub, CYAN), ("white", wb, INK))):
            yy = y + 86 + i * 16
            d.text((PAD, yy - 2), name, font=f["mono_s"], fill=MUTED)
            d.rectangle([PAD + 70, yy + 2, PANEL_W - PAD - 48, yy + 8], fill=RAISED)
            d.rectangle(
                [PAD + 70, yy + 2, PAD + 70 + round((PANEL_W - 2 * PAD - 118) * v), yy + 8],
                fill=col,
            )
            d.text(
                (PANEL_W - PAD, yy - 2), f"{v * 100:.0f}%", font=f["mono_s"], fill=INK, anchor="ra"
            )
        d.text(
            (PAD, y + 122),
            f"{fi.metrics['carried_over']} windows carried over from the previous frame",
            font=f["mono_s"],
            fill=MUTED,
        )
        # credits
        cy0 = 1080 - 12 - 11 * len(self.credits)
        d.line([(PAD, cy0 - 6), (PANEL_W - PAD, cy0 - 6)], fill=LINE)
        for i, line in enumerate(self.credits):
            d.text(
                (PAD, cy0 + 11 * i),
                _fit(d, line, f["tiny"], PANEL_W - 2 * PAD),
                font=f["tiny"],
                fill=FAINT,
            )
        return p

    def _label(self, d, x, y, text) -> None:
        d.text((x, y), text, font=self.f["label"], fill=MUTED)

    def _map(self, cells, feat) -> Image.Image:
        w, h = self.map_size
        for c in cells:  # accumulate this frame's places
            x, y = self._to_px(*self.sets[c.grid].meta[c.cand, :2])
            if 0 <= x < w and 0 <= y < h:
                self.heat[int(y), int(x)] += 1
        img = self.map_base.copy()
        glow = np.minimum(np.asarray(Image.fromarray(np.minimum(self.heat * 255, 255).astype(np.uint8))
                                     .filter(ImageFilter.MaxFilter(3))), 255) / 255.0  # fmt: skip
        tint = np.array((20, 110, 130), np.float32)
        arr = np.asarray(img).astype(np.float32)
        arr = arr * (1 - 0.8 * glow[..., None]) + tint * 0.8 * glow[..., None]
        img = Image.fromarray(arr.astype(np.uint8))
        d = ImageDraw.Draw(img)
        for i, c in enumerate(cells):
            cx, cy, gw, gh, rot, _, _ = self._footprint(c)
            poly = [self._to_px(*pt) for pt in footprint_corners(cx, cy, gw, gh, rot)]
            if i != feat:
                d.polygon(poly, outline=CYAN_INK)
        cx, cy, gw, gh, rot, _, _ = self._footprint(cells[feat])
        poly = [self._to_px(*pt) for pt in footprint_corners(cx, cy, gw, gh, rot)]
        d.line(poly + [poly[0]], fill=MAGENTA, width=2)
        return img

    def _local(self, sc, cx, cy, gw, gh, rot, size) -> Image.Image:
        """The featured window in its surroundings (north up), dimmed, with its footprint."""
        lw, lh = size
        span = max(gw, gh) * 2.6  # ground metres across
        mpp = span / lw
        T = sc.transform
        xs = cx + (np.arange(lw) + 0.5 - lw / 2) * mpp
        ys = cy - (np.arange(lh) + 0.5 - lh / 2) * mpp
        X, Y = np.meshgrid(xs, ys)
        rc = np.array([(T.f - Y) / (-T.e) - 0.5, (X - T.c) / T.a - 0.5])
        rgb = np.stack([map_coordinates(sc.img[k], rc, order=1, cval=0) for k in range(3)], -1)
        grey = rgb.mean(-1, keepdims=True)
        dim = (0.45 * (0.6 * rgb + 0.4 * grey) + 0.55 * np.array(SURFACE)).astype(np.uint8)
        img = Image.fromarray(dim)
        d = ImageDraw.Draw(img)
        to = lambda x, y: ((x - cx) / mpp + lw / 2, (cy - y) / mpp + lh / 2)  # noqa: E731
        poly = [to(*pt) for pt in footprint_corners(cx, cy, gw, gh, rot)]
        d.line(poly + [poly[0]], fill=MAGENTA, width=2)
        # north arrow and scale bar
        d.text((lw - 10, 4), "N", font=self.f["tiny"], fill=INK, anchor="ma")
        d.line([(lw - 10, 16), (lw - 10, 28)], fill=INK, width=1)
        d.polygon([(lw - 13, 19), (lw - 10, 14), (lw - 7, 19)], fill=INK)
        km = 1 if span < 9000 else 2
        bar = km * 1000 / mpp
        d.line([(6, lh - 8), (6 + bar, lh - 8)], fill=INK, width=2)
        d.text((6, lh - 22), f"{km} km", font=self.f["tiny"], fill=INK)
        return img

    def compose(self, frame: np.ndarray, fi: FrameInfo) -> Image.Image:
        """Full monitor frame: labelled mosaic + panel."""
        feat = self.featured(fi, self.recent)
        labels = [(c.box, self.namer.name(*self.sets[c.grid].meta[c.cand, :2])) for c in fi.cells]
        self.recent = (self.recent + [labels[feat][1]])[-FEATURE_MEMORY:]
        mosaic = label_tiles(frame, labels)
        panel = self.panel(fi, feat)
        if mosaic.height != panel.height:  # the panel is laid out at 1080 px; scale to fit
            panel = panel.resize(
                (panel_width(mosaic.height), mosaic.height), Image.Resampling.LANCZOS
            )
        out = Image.new("RGB", (mosaic.width + panel.width, mosaic.height), BG)
        out.paste(mosaic, (0, 0))
        out.paste(panel, (mosaic.width, 0))
        return out


def panel_width(height: int) -> int:
    """Panel width for an output height (480 px at 1080), even for the encoder."""
    return 2 * round(PANEL_W * height / 1080 / 2)
