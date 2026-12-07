"""Assignment manifests (JSON + CSV): every output cell traced to its tile, place and source."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from . import __version__
from . import features as F
from .matching import METRIC_DOCS

MANIFEST_SCHEMA = "sgs-mosaic-manifest/1"

CSV_COLUMNS = [
    "frame",
    "timestamp_ms",
    "cell_x",
    "cell_y",
    "tile_id",
    "match_cost",
    "target_luminance",
    "tile_luminance",
    "centroid_lat",
    "centroid_lon",
    "bounds_wkt",
    "planning_areas",
    "scene_identifier",
    "acquisition_date",
    "source_gsd_m",
    "zoom",
    "rotation_deg",
    "provider",
    "licence_name",
]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_pixels(img) -> str:
    return hashlib.sha256(np.asarray(img).tobytes()).hexdigest()


def frame_cells(library, grid, match, frame: int = 0, timestamp_ms: int | None = 0) -> list[dict]:
    cells = []
    for c, i in enumerate(match.tile_idx):
        t = library.tiles[int(i)]
        src = library.sources[t["source_id"]]
        cells.append(
            {
                "frame": frame,
                "timestamp_ms": timestamp_ms,
                "cell_x": c % grid.cols,
                "cell_y": c // grid.cols,
                "tile_id": t["id"],
                "match_cost": round(float(match.cost[c]), 6),
                "target_luminance": round(float(match.target_features[c, F.SL_MEAN]), 6),
                "tile_luminance": round(float(library.features[int(i), F.SL_MEAN]), 6),
                "centroid_lat": round(t["centroid_lat"], 7),
                "centroid_lon": round(t["centroid_lon"], 7),
                "bounds_wkt": t["bounds_wkt"],
                "planning_areas": t["planning_areas"],
                "scene_identifier": src["scene_identifier"],
                "acquisition_date": src["acquisition_date"],
                "source_gsd_m": t["source_gsd_m"],
                "zoom": t.get("zoom", 1.0),
                "rotation_deg": t.get("rotation_deg", 0.0),
                "footprint_m": [t["footprint_w_m"], t["footprint_h_m"]],
                "provider": src["provider"],
                "licence_name": src["licence_name"],
            }
        )
    return cells


def sources_used(library, tile_indices) -> list[dict]:
    used = sorted({library.tiles[int(i)]["source_id"] for i in tile_indices})
    out = []
    for sid in used:
        s = library.sources[sid]
        out.append(
            {
                k: s[k]
                for k in (
                    "provider",
                    "source_name",
                    "scene_identifier",
                    "acquisition_date",
                    "source_gsd_m",
                    "licence_name",
                    "licence_url",
                    "usage_constraints",
                    "attribution",
                    "synthetic",
                )
            }
        )
    return out


def build_manifest(
    *,
    library,
    grid,
    cfg,
    frames: list[dict],
    target: dict,
    output: dict,
    tile_indices,
    extra: dict | None = None,
) -> dict:
    srcs = sources_used(library, tile_indices)
    return {
        "schema": MANIFEST_SCHEMA,
        "generator": f"sg-satellite-studio {__version__}",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "matching": cfg.to_dict(),
        "library": {
            "name": library.info["name"],
            "snapshot_sha256": library.info["snapshot_sha256"],
            "tiling_version": library.info["tiling_version"],
            "feature_version": library.info["feature_version"],
            "tiling": library.info["tiling"],
            "accepted_tiles": library.info["accepted_tiles"],
            "boundary": library.info["boundary"],
            "synthetic": library.info.get("synthetic", False),
        },
        "grid": {"cols": grid.cols, "rows": grid.rows, "width": grid.width, "height": grid.height},
        "target": target,
        "output": output,
        "metric_definitions": METRIC_DOCS,
        "sources": srcs,
        "attribution": sorted({s["attribution"] for s in srcs}),
        **(extra or {}),
        "frames": frames,
    }


def write_json(manifest: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=1))
    return path


def write_csv(manifest: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for fr in manifest["frames"]:
            for cell in fr["cells"]:
                row = dict(cell)
                row["planning_areas"] = ";".join(cell["planning_areas"])
                w.writerow({k: row.get(k) for k in CSV_COLUMNS})
    return path
