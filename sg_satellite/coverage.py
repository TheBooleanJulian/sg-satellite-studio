"""Tile-coverage inspection: footprint GeoJSON and an atlas image of the library."""

from __future__ import annotations

import json
from pathlib import Path

import rasterio.features
import shapely
from PIL import Image, ImageDraw
from rasterio.transform import from_origin

from . import boundary, catalog, geo
from .library import Library


def footprints_geojson(library: Library, path: Path, include_rejected: bool = True) -> Path:
    con = catalog.connect(library.path / "catalog.sqlite")
    q = "SELECT * FROM satellite_tiles" + ("" if include_rejected else " WHERE status='accepted'")
    feats = []
    for r in con.execute(q + " ORDER BY id"):
        t = catalog.tile_dict(r)
        geom = shapely.from_wkt(t["bounds_wkt"])
        props = {
            k: t[k]
            for k in (
                "id",
                "status",
                "reject_reason",
                "source_id",
                "zoom",
                "rotation_deg",
                "mean_luminance",
                "valid_pixel_ratio",
                "cloud_score",
                "water_ratio",
                "coverage_ratio",
                "source_gsd_m",
                "planning_areas",
            )
        }
        feats.append({"type": "Feature", "properties": props, "geometry": geom.__geo_interface__})
    con.close()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    return path


def atlas(library: Library, path: Path, metres_per_px: float = 40.0) -> Path:
    """Every accepted tile drawn at its real location; footprints with no usable tile in red."""
    bpath_areas = boundary.load_planning_areas(library.path / "boundary.geojson")
    cov = boundary.coverage_geometry(bpath_areas, geo.SVY21)
    minx, miny, maxx, maxy = cov.buffer(1500).bounds
    W, H = int((maxx - minx) / metres_per_px), int((maxy - miny) / metres_per_px)
    img = Image.new("RGB", (W, H), (5, 6, 13))
    T = from_origin(minx, maxy, metres_per_px, metres_per_px)
    land = rasterio.features.rasterize([(cov, 1)], out_shape=(H, W), transform=T, dtype="uint8")
    img.paste((30, 34, 60), mask=Image.fromarray(land * 255))

    def to_px(x, y):
        return (x - minx) / metres_per_px, (maxy - y) / metres_per_px

    con = catalog.connect(library.path / "catalog.sqlite")
    draw = ImageDraw.Draw(img)
    filled = {
        (r["grid_x"], r["grid_y"])
        for r in con.execute(
            "SELECT grid_x, grid_y FROM satellite_tiles WHERE status='accepted' "
            "AND zoom = 1 AND rotation_deg = 0"
        )
    }
    # Only the base variant (zoom 1, rotation 0) is drawn; other variants overlap it.
    for r in con.execute(
        "SELECT * FROM satellite_tiles WHERE zoom = 1 AND rotation_deg = 0 ORDER BY status, id"
    ):
        t = catalog.tile_dict(r)
        if t["status"] != "accepted" and (t["grid_x"], t["grid_y"]) in filled:
            continue  # another acquisition already fills this footprint
        x0, y0, x1, y1 = t["bounds_svy21"]
        (px0, py0), (px1, py1) = to_px(x0, y1), to_px(x1, y0)
        box = (round(px0), round(py0), round(px1), round(py1))
        if t["status"] == "accepted":
            tile = Image.open(library.path / t["preview_path"]).convert("RGB")
            img.paste(tile.resize((box[2] - box[0], box[3] - box[1])), box[:2])
        else:
            draw.rectangle(box, outline=(200, 40, 60))
    con.close()
    # boundary outline on top
    for poly in getattr(cov, "geoms", [cov]):
        for ring in [poly.exterior, *poly.interiors]:
            draw.line([to_px(x, y) for x, y in ring.coords], fill=(0, 229, 255), width=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path
