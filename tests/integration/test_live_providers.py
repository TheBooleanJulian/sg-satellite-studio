"""Live checks against the real, anonymous data sources. Run with: pytest -m network"""

import pytest
import shapely

from sg_satellite.ingestion.sentinel2 import Sentinel2Provider

pytestmark = pytest.mark.network


def test_earth_search_finds_singapore_scenes():
    scenes = Sentinel2Provider().search_scenes(
        shapely.box(103.6, 1.15, 104.1, 1.47), ("2023-01-01", "2023-12-31"), 20, limit=10
    )
    assert scenes and all("48NUG" in s.scene_id for s in scenes)
    prov = Sentinel2Provider().get_provenance(scenes[0].scene_id)
    assert prov["image_asset"]["href"].endswith("TCI.tif")
