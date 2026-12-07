"""Reproject a downloaded scene to SVY21 (EPSG:3414) at its native ground sampling distance.

The output grid uses the source GSD (10 m for Sentinel-2 TCI): we resample once onto the local
projected grid and never upscale. The quality mask (20 m native for Sentinel-2 SCL) is
nearest-neighbour resampled onto the same 10 m grid so it can be indexed alongside the image;
its native 20 m resolution stays recorded in provenance.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import rasterio
from rasterio.warp import Resampling, aligned_target, calculate_default_transform, reproject

from . import geo
from .ingestion.base import Quality

log = logging.getLogger(__name__)

PREPARE_VERSION = "prep-v1"


def prepare_scene(
    download_dir: Path,
    out_dir: Path,
    *,
    dst_crs: str = geo.SVY21,
    resampling: str = "bilinear",
) -> dict:
    prov = json.loads((download_dir / "provenance.json").read_text())
    gsd = float(prov["source_gsd_m"])
    out_dir.mkdir(parents=True, exist_ok=True)
    image_out = out_dir / "image.tif"
    quality_out = out_dir / "quality.tif"

    with rasterio.open(download_dir / "image.tif") as src:
        transform, width, height = calculate_default_transform(
            src.crs, dst_crs, src.width, src.height, *src.bounds, resolution=gsd
        )
        transform, width, height = aligned_target(transform, width, height, gsd)
        image = np.zeros((src.count, height, width), dtype=np.uint8)
        for b in range(src.count):
            reproject(
                rasterio.band(src, b + 1),
                image[b],
                src_nodata=0,
                dst_transform=transform,
                dst_crs=dst_crs,
                dst_nodata=0,
                resampling=Resampling[resampling],
            )
        src_crs = src.crs.to_string()

    quality = np.zeros((height, width), dtype=np.uint8)  # Quality.NODATA everywhere by default
    qpath = download_dir / "quality.tif"
    if qpath.exists():
        with rasterio.open(qpath) as src:
            reproject(
                rasterio.band(src, 1),
                quality,
                src_nodata=None,
                dst_transform=transform,
                dst_crs=dst_crs,
                dst_nodata=Quality.NODATA,
                resampling=Resampling.nearest,
            )
    else:
        # No provider mask: only nodata can be detected; flag that clouds are unknown.
        quality[:] = Quality.CLEAR
    quality[~image.any(axis=0)] = Quality.NODATA

    profile = {
        "driver": "GTiff",
        "width": width,
        "height": height,
        "crs": dst_crs,
        "transform": transform,
        "compress": "deflate",
        "tiled": True,
        "blockxsize": 512,
        "blockysize": 512,
    }
    with rasterio.open(image_out, "w", count=3, dtype="uint8", nodata=0, **profile) as out:
        out.write(image)
    with rasterio.open(quality_out, "w", count=1, dtype="uint8", **profile) as out:
        out.write(quality, 1)

    counts = np.bincount(quality.ravel(), minlength=len(Quality))
    info = {
        "prepare_version": PREPARE_VERSION,
        "scene_identifier": prov["scene_identifier"],
        "source_crs": src_crs,
        "crs": dst_crs,
        "transform": list(transform)[:6],
        "width": width,
        "height": height,
        "output_gsd_m": gsd,
        "source_gsd_m": gsd,
        "mask_native_gsd_m": prov.get("mask_gsd_m"),
        "image_resampling": resampling,
        "mask_resampling": "nearest",
        "mask_available": qpath.exists(),
        "note": "Resampled once onto the SVY21 grid at the native GSD; not upscaled.",
        "quality_pixel_counts": {q.name: int(counts[q]) for q in Quality},
        "prepared_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (out_dir / "provenance.json").write_text(json.dumps(prov, indent=2))
    (out_dir / "prepared.json").write_text(json.dumps(info, indent=2))
    log.info("prepared %s: %dx%d px at %s m", prov["scene_identifier"], width, height, gsd)
    return info
