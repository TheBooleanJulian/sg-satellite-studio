import numpy as np
import pytest
import shapely

from sg_satellite.ingestion import sentinel2
from sg_satellite.ingestion.base import Quality, validate_provenance


def _item(sid, date, cloud):
    return {
        "id": sid,
        "properties": {
            "datetime": date,
            "eo:cloud_cover": cloud,
            "proj:epsg": 32648,
            "platform": "sentinel-2b",
            "grid:code": "MGRS-48NUG",
        },
        "assets": {"visual": {"href": "https://x/TCI.tif"}, "scl": {"href": "https://x/SCL.tif"}},
        "links": [{"rel": "license", "href": "https://licence"}],
    }


def test_scl_mapping_covers_every_class():
    scl = np.arange(13, dtype=np.uint8)
    q = sentinel2.scl_to_quality(scl)
    assert q[0] == Quality.NODATA
    assert q[3] == Quality.SHADOW
    assert q[6] == Quality.WATER
    assert set(q[[8, 9, 10]]) == {Quality.CLOUD}
    assert set(q[[2, 4, 5, 7]]) == {Quality.CLEAR}
    assert q[12] == Quality.INVALID  # undefined codes are never treated as valid


def test_search_paginates_and_sorts_deterministically(monkeypatch):
    pages = [
        {
            "features": [
                _item("B", "2024-01-01T03:00:00Z", 5.0),
                _item("A", "2023-01-01T03:00:00Z", 5.0),
            ],
            "links": [{"rel": "next", "href": "https://stac/search?page=2", "body": {"page": 2}}],
        },
        {"features": [_item("C", "2025-01-01T03:00:00Z", 1.0)], "links": []},
    ]
    calls = []

    def fake(url, payload=None, **kw):
        calls.append((url, payload))
        return pages[len(calls) - 1]

    monkeypatch.setattr(sentinel2, "request_json", fake)
    p = sentinel2.Sentinel2Provider("https://stac", "col")
    scenes = p.search_scenes(
        shapely.box(103.6, 1.15, 104.1, 1.47), ("2023-01-01", "2025-12-31"), 20
    )
    assert [s.scene_id for s in scenes] == ["C", "B", "A"]  # cloud asc, then newest first
    assert scenes[0].native_crs == "EPSG:32648"
    assert calls[0][1]["query"] == {"eo:cloud_cover": {"lte": 20}}
    assert calls[1] == ("https://stac/search?page=2", {"page": 2})


def test_provenance_is_complete_and_honest(monkeypatch):
    monkeypatch.setattr(
        sentinel2, "request_json", lambda *a, **k: _item("S", "2023-03-16T03:37:51Z", 8.5)
    )
    prov = sentinel2.Sentinel2Provider("https://stac", "col").get_provenance("S")
    validate_provenance(prov)
    assert prov["source_gsd_m"] == 10.0 and prov["mask_gsd_m"] == 20.0
    assert prov["attribution"] == "Contains modified Copernicus Sentinel data 2023"
    assert prov["licence_url"] == "https://licence"
    assert "not a mask" in prov["scene_cloud_cover_note"]


def test_validate_provenance_rejects_missing_licence():
    with pytest.raises(ValueError, match="licence_name"):
        validate_provenance(
            {
                "provider": "x",
                "source_name": "x",
                "scene_identifier": "x",
                "acquisition_date": "x",
                "source_gsd_m": 10,
                "licence_url": "x",
                "usage_constraints": "x",
                "attribution": "x",
            }
        )
