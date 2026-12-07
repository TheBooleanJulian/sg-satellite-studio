"""Zoom and rotation tile variants: geometry, exact sampling, provenance and stable ids."""

import sqlite3

import numpy as np
import pytest
import rasterio
import shapely

from sg_satellite import geo
from sg_satellite.library import (
    Library,
    TilingConfig,
    _sample,
    _sample_coords,
    build_library,
    footprint_corners,
)


def test_footprint_corners_rotate_about_centre():
    c0 = footprint_corners(100.0, 200.0, 480, 270, 0)
    assert c0[0] == pytest.approx((-140.0, 335.0))
    c90 = shapely.Polygon(footprint_corners(100.0, 200.0, 480, 270, 90))
    minx, miny, maxx, maxy = c90.bounds
    assert (maxx - minx, maxy - miny) == pytest.approx((270, 480))
    assert c90.area == pytest.approx(480 * 270)
    assert (c90.centroid.x, c90.centroid.y) == pytest.approx((100.0, 200.0))


@pytest.fixture
def scene(fixture_library, data_dir):
    with rasterio.open(data_dir / "processed" / "scenes" / "FIXTURE_7" / "image.tif") as src:
        return src.read(), src.transform


def test_unrotated_sampling_equals_pixel_window(scene):
    image, T = scene
    x0, y1 = T.c + 100 * 10, T.f - 50 * 10  # pixel (row 50, col 100)
    coords = _sample_coords(T, x0 + 240, y1 - 135, 480, 270, 0.0, 48, 27)
    sampled = np.rint(_sample(image[0].astype(np.float32), coords, 1)).astype(np.uint8)
    assert np.array_equal(sampled, image[0, 50:77, 100:148])


def test_180_rotation_is_an_exact_flip(scene):
    image, T = scene
    x0, y1 = T.c + 100 * 10, T.f - 50 * 10
    coords = _sample_coords(T, x0 + 240, y1 - 135, 480, 270, 180.0, 48, 27)
    sampled = np.rint(_sample(image[1].astype(np.float32), coords, 1)).astype(np.uint8)
    assert np.array_equal(sampled, image[1, 50:77, 100:148][::-1, ::-1])


def test_variant_library_records_true_footprints(fixture_library, data_dir):
    path, base_info = fixture_library
    base_ids = set(Library.load(path).ids)
    scene = data_dir / "processed" / "scenes" / "FIXTURE_7"
    cfg = TilingConfig(
        tile_w_m=480, tile_h_m=270, cloud_buffer_m=50, zooms=(0.5, 1.0, 2.0), rotations=(0, 90, 45)
    )
    info = build_library(
        "variants", [scene], cfg, boundary_path=data_dir / "boundaries" / "fixture.geojson"
    )
    lib = Library.load(info["name"])
    assert len(lib.ids) > base_info["accepted_tiles"]
    assert base_ids <= set(lib.ids)  # the default variant keeps its original ids
    con = sqlite3.connect(lib.path / "catalog.sqlite")
    rows = con.execute(
        "SELECT zoom, rotation_deg, footprint_w_m, footprint_h_m, width_px, height_px, bounds_wkt "
        "FROM satellite_tiles WHERE status='accepted'"
    ).fetchall()
    seen = {(z, r) for z, r, *_ in rows}
    assert {(0.5, 0.0), (1.0, 90.0), (2.0, 45.0)} <= seen
    for z, _r, fw, fh, pw, ph, wkt in rows:
        assert (fw, fh) == pytest.approx((480 / z, 270 / z))
        assert pw == round(fw / 10) and ph == max(4, round(fh / 10))  # native GSD, no upscale
        area = geo.transform_geom(shapely.from_wkt(wkt), geo.WGS84, geo.SVY21).area
        assert area == pytest.approx(fw * fh, rel=1e-4)
    for t in lib.tiles:
        assert lib.tile_image(lib.ids.index(t["id"])).size == (t["width_px"], t["height_px"])


def test_zoom_out_of_range_rejected(fixture_library, data_dir):
    scene = data_dir / "processed" / "scenes" / "FIXTURE_7"
    with pytest.raises(ValueError, match="zoom"):
        build_library(
            "bad",
            [scene],
            TilingConfig(tile_w_m=480, tile_h_m=270, zooms=(50.0,)),
            boundary_path=data_dir / "boundaries" / "fixture.geojson",
        )
