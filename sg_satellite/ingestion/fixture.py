"""Synthetic test-fixture provider. NOT satellite imagery.

Generates a small, deterministic, clearly labelled RGB raster plus quality mask so the whole
pipeline (prepare -> tile -> features -> match -> compose) can be tested offline. Its
provenance says it is synthetic, and the library builder refuses to mix it with real sources
unless explicitly allowed.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

from .. import geo
from .base import ImageryProvider, Quality, Scene, SceneDownload

PROVIDER = "test-fixture"
FIXTURE_ORIGIN_SVY21 = (20000.0, 40000.0)  # upper-left x, y in metres, inside Singapore
FIXTURE_GSD_M = 10.0


def make_fixture_arrays(
    width: int = 480, height: int = 270, seed: int = 7
) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic RGB gradient + noise image and a quality mask with a 'cloud' patch."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width]
    base = (xx / (width - 1)) * 0.7 + (yy / (height - 1)) * 0.3
    stripes = 0.15 * np.sin(xx / 7.0) * np.cos(yy / 11.0)
    lum = np.clip(base + stripes + rng.normal(0, 0.04, base.shape), 0, 1)
    rgb = np.stack([lum * 0.9, lum, lum * 0.8]) * 254 + 1  # avoid 0 (nodata)
    quality = np.full((height, width), Quality.CLEAR, dtype=np.uint8)
    quality[: height // 6, : width // 6] = Quality.CLOUD
    quality[height // 6 : height // 6 + 6, : width // 6] = Quality.SHADOW
    quality[-height // 5 :, -width // 5 :] = Quality.WATER
    return rgb.astype(np.uint8), quality


class FixtureProvider(ImageryProvider):
    name = PROVIDER

    def __init__(self, width: int = 480, height: int = 270, seed: int = 7):
        self.width, self.height, self.seed = width, height, seed

    def search_scenes(self, coverage, date_range, cloud_cover_max, limit=100):
        return [
            Scene(
                scene_id=f"FIXTURE_{self.seed}",
                provider=PROVIDER,
                acquired="2000-01-01T00:00:00Z",
                scene_cloud_cover=0.0,
                native_crs=geo.SVY21,
            )
        ]

    def get_provenance(self, scene_id):
        return {
            "provider": PROVIDER,
            "source_name": "SYNTHETIC TEST FIXTURE - NOT SATELLITE IMAGERY",
            "scene_identifier": scene_id,
            "acquisition_date": "2000-01-01T00:00:00Z",
            "source_gsd_m": FIXTURE_GSD_M,
            "mask_gsd_m": FIXTURE_GSD_M,
            "licence_name": "Generated test data (no licence restrictions)",
            "licence_url": "about:blank",
            "usage_constraints": "Testing only. Must never be presented as real imagery.",
            "attribution": "Synthetic fixture",
            "synthetic": True,
        }

    def download_scene(self, scene_id, destination, coverage=None):
        destination.mkdir(parents=True, exist_ok=True)
        rgb, quality = make_fixture_arrays(self.width, self.height, self.seed)
        x0, y0 = FIXTURE_ORIGIN_SVY21
        profile = {
            "driver": "GTiff",
            "width": self.width,
            "height": self.height,
            "crs": geo.SVY21,
            "transform": from_origin(x0, y0, FIXTURE_GSD_M, FIXTURE_GSD_M),
        }
        image_path = destination / "image.tif"
        quality_path = destination / "quality.tif"
        with rasterio.open(image_path, "w", count=3, dtype="uint8", nodata=0, **profile) as out:
            out.write(rgb)
        with rasterio.open(quality_path, "w", count=1, dtype="uint8", **profile) as out:
            out.write(quality, 1)
        prov = self.get_provenance(scene_id)
        (destination / "provenance.json").write_text(json.dumps(prov, indent=2))
        return SceneDownload(scene_id, image_path, quality_path, prov)


def fixture_extent_svy21(width: int = 480, height: int = 270) -> tuple[float, float, float, float]:
    x0, y0 = FIXTURE_ORIGIN_SVY21
    return x0, y0 - height * FIXTURE_GSD_M, x0 + width * FIXTURE_GSD_M, y0


def write_fixture_boundary(path: Path, width: int = 480, height: int = 270) -> Path:
    """A synthetic 'boundary' GeoJSON covering most of the fixture raster (WGS84)."""
    minx, miny, maxx, maxy = fixture_extent_svy21(width, height)
    inset = 200.0
    left = geo.bounds_polygon(minx + inset, miny + inset, (minx + maxx) / 2, maxy - inset)
    right = geo.bounds_polygon((minx + maxx) / 2, miny + inset, maxx - inset, maxy - inset)
    feats = []
    for name, g in (("FIXTURE WEST", left), ("FIXTURE EAST", right)):
        g84 = geo.transform_geom(g, geo.SVY21, geo.WGS84)
        feats.append(
            {
                "type": "Feature",
                "properties": {"PLN_AREA_N": name, "PLN_AREA_C": name[:2], "REGION_N": "TEST"},
                "geometry": json.loads(json.dumps(g84.__geo_interface__)),
            }
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    return path
