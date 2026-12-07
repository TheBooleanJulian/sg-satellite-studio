import json

import pytest
import shapely

from sg_satellite import boundary, geo
from sg_satellite.ingestion.fixture import fixture_extent_svy21, write_fixture_boundary

# SVY21 / Singapore TM as published by SLA: origin 1 deg 22' 00" N, 103 deg 50' 00" E,
# false easting 28001.642 m, false northing 38744.572 m, scale factor 1.0, WGS84 ellipsoid.
ORIGIN_LON = 103 + 50 / 60
ORIGIN_LAT = 1 + 22 / 60


def test_svy21_origin_maps_to_false_easting_northing():
    x, y = geo.transform_points([ORIGIN_LON], [ORIGIN_LAT], geo.WGS84, geo.SVY21)
    assert x[0] == pytest.approx(28001.642, abs=0.01)
    assert y[0] == pytest.approx(38744.572, abs=0.01)


def test_round_trip_and_metric_distance():
    x, y = geo.transform_points([103.8, 103.9], [1.3, 1.3], geo.WGS84, geo.SVY21)
    lon, lat = geo.transform_points(x, y, geo.SVY21, geo.WGS84)
    assert lon == pytest.approx([103.8, 103.9], abs=1e-9)
    assert lat == pytest.approx([1.3, 1.3], abs=1e-9)
    # 0.1 degree of longitude near the equator is about 11.1 km
    assert abs(x[1] - x[0]) == pytest.approx(11_130, rel=0.01)


def test_transform_geom_preserves_area_in_svy21():
    box = geo.bounds_polygon(20000, 30000, 21000, 30500)
    back = geo.transform_geom(geo.transform_geom(box, geo.SVY21, geo.WGS84), geo.WGS84, geo.SVY21)
    assert back.area == pytest.approx(500_000, rel=1e-6)


def test_boundary_load_union_and_area_index(tmp_path):
    path = write_fixture_boundary(tmp_path / "b.geojson")
    areas = boundary.load_planning_areas(path)
    assert [a.name for a in areas] == ["FIXTURE EAST", "FIXTURE WEST"]
    cov = boundary.coverage_geometry(areas, geo.SVY21)
    minx, miny, maxx, maxy = fixture_extent_svy21()
    assert cov.area == pytest.approx((maxx - minx - 400) * (maxy - miny - 400), rel=1e-3)
    idx = boundary.AreaIndex(areas)
    mid = (minx + maxx) / 2
    straddle = geo.bounds_polygon(mid - 100, miny + 500, mid + 100, miny + 700)
    assert idx.intersecting(straddle) == ["FIXTURE EAST", "FIXTURE WEST"]
    west_only = geo.bounds_polygon(minx + 300, miny + 500, minx + 400, miny + 600)
    assert idx.intersecting(west_only) == ["FIXTURE WEST"]


def test_missing_boundary_has_helpful_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="fetch-boundary"):
        boundary.load_planning_areas(tmp_path / "nope.geojson")


def test_boundary_handles_3d_and_invalid_geometry(tmp_path):
    bowtie = [
        [[103.8, 1.3, 5], [103.81, 1.31, 5], [103.81, 1.3, 5], [103.8, 1.31, 5], [103.8, 1.3, 5]]
    ]
    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"PLN_AREA_N": "X"},
                "geometry": {"type": "Polygon", "coordinates": bowtie},
            }
        ],
    }
    p = tmp_path / "b.geojson"
    p.write_text(json.dumps(fc))
    (area,) = boundary.load_planning_areas(p)
    assert area.geometry.is_valid and not shapely.has_z(area.geometry)
