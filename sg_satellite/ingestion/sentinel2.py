"""Copernicus Sentinel-2 adapter (Element 84 Earth Search STAC, AWS-hosted cloud-optimised GeoTIFFs).

* Collection ``sentinel-2-c1-l2a`` (Sentinel-2 Collection 1, Level-2A surface reflectance).
* Image: the ``visual`` asset (TCI true-colour, uint8, built from B04/B03/B02, native 10 m).
* Mask: the ``scl`` asset (Scene Classification Layer, native **20 m**), mapped to generic
  :class:`~sg_satellite.ingestion.base.Quality` classes. It is a per-pixel mask; the scene's
  ``eo:cloud_cover`` is only a scene-level percentage and is never used as a mask.
* Only the window covering the area of interest is read (HTTP range requests), never the whole
  110 km granule. No credentials are needed: the bucket is public.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window
from shapely.geometry.base import BaseGeometry

from .. import config, geo
from ..net import request_json
from .base import ImageryProvider, Quality, Scene, SceneDownload, validate_provenance

log = logging.getLogger(__name__)

PROVIDER = "sentinel-2"
SOURCE_NAME = (
    "Copernicus Sentinel-2 Collection 1 Level-2A, TCI true colour (Element 84 Earth Search)"
)
LICENCE_NAME = "Legal Notice on the use of Copernicus Sentinel Data and Service Information"
LICENCE_URL = "https://sentinel.esa.int/documents/247904/690755/Sentinel_Data_Legal_Notice"
USAGE_CONSTRAINTS = (
    "Free, full and open access under the EU Copernicus data policy (Delegated Regulation (EU) "
    "No 1159/2013). Use, reproduction, distribution and modification are permitted, but must "
    "carry the attribution notice. Provided without warranty. Re-check the current Legal Notice "
    "before any commercial release."
)
ATTRIBUTION = "Contains modified Copernicus Sentinel data {year}"

IMAGE_ASSET = "visual"
MASK_ASSET = "scl"
IMAGE_GSD_M = 10.0
MASK_GSD_M = 20.0
AOI_BUFFER_M = 1000.0

# Sentinel-2 L2A Scene Classification Layer -> generic quality classes.
SCL_TO_QUALITY = {
    0: Quality.NODATA,  # no data
    1: Quality.INVALID,  # saturated or defective
    2: Quality.CLEAR,  # dark area pixels (kept valid; often dark built surfaces)
    3: Quality.SHADOW,  # cloud shadows
    4: Quality.CLEAR,  # vegetation
    5: Quality.CLEAR,  # not vegetated
    6: Quality.WATER,  # water
    7: Quality.CLEAR,  # unclassified
    8: Quality.CLOUD,  # cloud medium probability
    9: Quality.CLOUD,  # cloud high probability
    10: Quality.CLOUD,  # thin cirrus
    11: Quality.INVALID,  # snow / ice (not expected in Singapore)
}

GDAL_ENV = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
    "GDAL_HTTP_MAX_RETRY": "5",
    "GDAL_HTTP_RETRY_DELAY": "2",
    "GDAL_HTTP_MULTIRANGE": "YES",
    "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "YES",
    "AWS_NO_SIGN_REQUEST": "YES",
}


def scl_to_quality(scl: np.ndarray) -> np.ndarray:
    lut = np.full(256, Quality.INVALID, dtype=np.uint8)
    for k, v in SCL_TO_QUALITY.items():
        lut[k] = v
    return lut[scl]


def scene_from_item(item: dict) -> Scene:
    props = item["properties"]
    epsg = props.get("proj:epsg") or item.get("assets", {}).get(IMAGE_ASSET, {}).get("proj:epsg")
    if not epsg and props.get("proj:code"):
        epsg = str(props["proj:code"]).split(":")[-1]
    return Scene(
        scene_id=item["id"],
        provider=PROVIDER,
        acquired=props["datetime"],
        scene_cloud_cover=props.get("eo:cloud_cover"),
        native_crs=f"EPSG:{epsg}" if epsg else "",
        properties=props,
    )


def _pixel_window(src, bounds: tuple[float, float, float, float]) -> Window:
    """Whole-pixel window covering ``bounds`` (in the raster's CRS), clipped to the raster."""
    t = src.transform
    minx, miny, maxx, maxy = bounds
    col0 = max(0, math.floor((minx - t.c) / t.a))
    col1 = min(src.width, math.ceil((maxx - t.c) / t.a))
    row0 = max(0, math.floor((maxy - t.f) / t.e))  # t.e is negative
    row1 = min(src.height, math.ceil((miny - t.f) / t.e))
    if col1 <= col0 or row1 <= row0:
        raise ValueError("area of interest does not overlap the scene raster")
    return Window(col0, row0, col1 - col0, row1 - row0)


def _read_window(href: str, aoi_wgs84: BaseGeometry, dest: Path) -> dict:
    with rasterio.Env(**GDAL_ENV), rasterio.open(href) as src:
        aoi = geo.transform_geom(aoi_wgs84, geo.WGS84, src.crs.to_string())
        window = _pixel_window(src, aoi.buffer(AOI_BUFFER_M).bounds)
        data = src.read(window=window)
        profile = src.profile.copy()
        profile.update(
            driver="GTiff",
            width=int(window.width),
            height=int(window.height),
            transform=src.window_transform(window),
            compress="deflate",
            tiled=True,
            blockxsize=512,
            blockysize=512,
        )
        profile.pop("photometric", None)
        info = {"crs": src.crs.to_string(), "res": list(src.res), "window": list(window.flatten())}
    dest.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(dest, "w", **profile) as out:
        out.write(data)
    return info


class Sentinel2Provider(ImageryProvider):
    name = PROVIDER

    def __init__(self, stac_url: str | None = None, collection: str | None = None):
        self.stac_url = (stac_url or config.STAC_URL).rstrip("/")
        self.collection = collection or config.STAC_COLLECTION
        self._items: dict[str, dict] = {}

    # -- discovery -----------------------------------------------------------------------
    def search_scenes(self, coverage, date_range, cloud_cover_max, limit=100):
        start, end = date_range
        payload = {
            "collections": [self.collection],
            "bbox": list(coverage.bounds),
            "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
            "query": {"eo:cloud_cover": {"lte": cloud_cover_max}},
            "limit": min(limit, 100),
        }
        items: list[dict] = []
        url = f"{self.stac_url}/search"
        while url and len(items) < limit:
            page = request_json(url, payload)
            items.extend(page.get("features", []))
            nxt = next((ln for ln in page.get("links", []) if ln.get("rel") == "next"), None)
            if not nxt:
                break
            url, payload = nxt["href"], nxt.get("body", payload)
        for it in items:
            self._items[it["id"]] = it
        scenes = [scene_from_item(it) for it in items[:limit]]
        # least cloudy first, then most recent, then id: deterministic order
        scenes.sort(key=lambda s: (s.scene_cloud_cover or 0.0, _neg_date(s.acquired), s.scene_id))
        return scenes

    def _item(self, scene_id: str) -> dict:
        if scene_id not in self._items:
            url = f"{self.stac_url}/collections/{self.collection}/items/{scene_id}"
            self._items[scene_id] = request_json(url)
        return self._items[scene_id]

    # -- provenance ----------------------------------------------------------------------
    def get_provenance(self, scene_id):
        item = self._item(scene_id)
        props = item["properties"]
        acquired = props["datetime"]
        licence_url = next(
            (ln["href"] for ln in item.get("links", []) if ln.get("rel") == "license"),
            LICENCE_URL,
        )
        prov = {
            "provider": PROVIDER,
            "source_name": SOURCE_NAME,
            "scene_identifier": scene_id,
            "acquisition_date": acquired,
            "source_gsd_m": IMAGE_GSD_M,
            "mask_gsd_m": MASK_GSD_M,
            "licence_name": LICENCE_NAME,
            "licence_url": licence_url,
            "usage_constraints": USAGE_CONSTRAINTS,
            "attribution": ATTRIBUTION.format(year=acquired[:4]),
            "stac_api": self.stac_url,
            "stac_collection": self.collection,
            "stac_item": f"{self.stac_url}/collections/{self.collection}/items/{scene_id}",
            "platform": props.get("platform"),
            "product_uri": props.get("s2:product_uri"),
            "processing_baseline": props.get("s2:processing_baseline"),
            "mgrs_tile": props.get("grid:code"),
            "scene_cloud_cover_pct": props.get("eo:cloud_cover"),
            "scene_cloud_cover_note": "scene-level percentage for the whole granule, not a mask",
            "sun_elevation_deg": props.get("view:sun_elevation"),
            "image_asset": {"key": IMAGE_ASSET, "href": item["assets"][IMAGE_ASSET]["href"]},
            "mask_asset": {"key": MASK_ASSET, "href": item["assets"][MASK_ASSET]["href"]},
            "native_crs": scene_from_item(item).native_crs,
        }
        validate_provenance(prov)
        return prov

    # -- download ------------------------------------------------------------------------
    def download_scene(self, scene_id, destination, coverage):
        prov = self.get_provenance(scene_id)
        destination.mkdir(parents=True, exist_ok=True)
        image_path = destination / "image.tif"
        scl_path = destination / "scl.tif"
        quality_path = destination / "quality.tif"
        log.info("reading %s window for %s", IMAGE_ASSET, scene_id)
        prov["image_window"] = _read_window(prov["image_asset"]["href"], coverage, image_path)
        log.info("reading %s window for %s", MASK_ASSET, scene_id)
        prov["mask_window"] = _read_window(prov["mask_asset"]["href"], coverage, scl_path)
        # SCL -> generic quality classes, still at native 20 m and native CRS.
        with rasterio.open(scl_path) as src:
            q = scl_to_quality(src.read(1))
            profile = src.profile.copy()
        profile.update(nodata=None)
        with rasterio.open(quality_path, "w", **profile) as out:
            out.write(q, 1)
        _validate_image(image_path)
        prov["retrieved_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        (destination / "stac_item.json").write_text(json.dumps(self._item(scene_id), indent=1))
        (destination / "provenance.json").write_text(json.dumps(prov, indent=2))
        return SceneDownload(scene_id, image_path, quality_path, prov)


def _validate_image(path: Path) -> None:
    with rasterio.open(path) as src:
        if src.count != 3 or src.dtypes[0] != "uint8":
            raise ValueError(
                f"{path.name}: expected 3-band uint8 RGB, got {src.count}x{src.dtypes}"
            )
        sample = src.read(out_shape=(3, max(1, src.height // 16), max(1, src.width // 16)))
        if not sample.any():
            raise ValueError(f"{path.name}: image window is entirely nodata")


def _neg_date(iso: str) -> str:
    # Sort helper: invert digits so later dates sort first in an ascending sort.
    return "".join(chr(ord("9") - ord(c) + ord("0")) if c.isdigit() else c for c in iso)
