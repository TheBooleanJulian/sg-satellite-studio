"""High-level operations used by the CLI (and later by the API/worker)."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import numpy as np
from PIL import Image

from . import boundary, config, manifest, matching
from . import features as F
from .composition import Grid, TileCache, cell_patches, compose, contact_sheet, fit_to_canvas
from .ingestion import get_provider
from .library import Library
from .prepare import prepare_scene

log = logging.getLogger(__name__)


# -- ingestion ---------------------------------------------------------------------------
def _state(path: Path) -> dict:
    f = path / "state.json"
    return json.loads(f.read_text()) if f.exists() else {}


def _set_state(path: Path, **kw) -> None:
    path.mkdir(parents=True, exist_ok=True)
    st = _state(path) | kw | {"updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (path / "state.json").write_text(json.dumps(st, indent=2))


def ingest(
    provider_name: str,
    *,
    scene_ids: list[str] | None = None,
    date_range: tuple[str, str] = ("2023-01-01", "2026-12-31"),
    max_cloud: float = 20.0,
    max_scenes: int = 4,
) -> list[dict]:
    """Search, download and prepare scenes. Already-prepared scenes are skipped (idempotent)."""
    bpath = boundary.default_path()
    if not bpath.exists():
        boundary.fetch_boundary()
    coverage = boundary.coverage_geometry(boundary.load_planning_areas(bpath))
    provider = get_provider(provider_name)
    if not scene_ids:
        scenes = provider.search_scenes(coverage, date_range, max_cloud)
        scene_ids = [s.scene_id for s in scenes[:max_scenes]]
        log.info("selected %d scenes: %s", len(scene_ids), scene_ids)
    results = []
    for sid in scene_ids:
        raw = config.source_dir() / provider_name / sid
        prepared = config.scenes_dir() / sid
        if _state(prepared).get("status") == "prepared":
            log.info("%s already prepared, skipping", sid)
            results.append({"scene_id": sid, "status": "prepared", "skipped": True})
            continue
        try:
            if _state(raw).get("status") != "downloaded":
                _set_state(raw, status="downloading", error=None)
                provider.download_scene(sid, raw, coverage)
                _set_state(raw, status="downloaded")
            info = prepare_scene(raw, prepared)
            _set_state(prepared, status="prepared", error=None)
            results.append({"scene_id": sid, "status": "prepared", **info["quality_pixel_counts"]})
        except Exception as exc:  # record failure and continue with other scenes
            log.exception("ingest of %s failed", sid)
            _set_state(raw, status="failed", error=str(exc))
            results.append({"scene_id": sid, "status": "failed", "error": str(exc)})
    return results


def prepared_scene_dirs(include_synthetic: bool = False) -> list[Path]:
    root = config.scenes_dir()
    if not root.exists():
        return []
    out = []
    for d in sorted(root.iterdir()):
        if _state(d).get("status") != "prepared":
            continue
        prov = json.loads((d / "provenance.json").read_text())
        if prov.get("synthetic") and not include_synthetic:
            continue
        out.append(d)
    return out


# -- single-frame mosaic -----------------------------------------------------------------
def mosaic_image(
    library: Library,
    input_path: Path,
    output_path: Path,
    *,
    grid_cr: tuple[int, int] = (32, 32),
    size: tuple[int, int] = (1920, 1080),
    fit: str = "pad",
    cfg: matching.MatchConfig | None = None,
    lum_correction: float = 0.0,
    render_mode: str = "colour",
    write_extras: bool = True,
) -> dict:
    cfg = cfg or matching.MatchConfig()
    grid = Grid(grid_cr[0], grid_cr[1], size[0], size[1])
    timings = {}
    t0 = time.perf_counter()
    canvas = fit_to_canvas(Image.open(input_path), size, fit)
    patches = cell_patches(canvas, grid)
    timings["target_features_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    lum_range = matching.luminance_range(library.features, cfg.mapping_percentiles)
    base_pen = matching.tile_quality_penalty(library.tiles, cfg.weights)
    match = matching.match_frame(
        patches,
        library.features,
        cfg,
        lum_range=lum_range,
        base_penalty=base_pen,
        ctx=library.context(),
    )
    timings["match_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    cache = TileCache(library)
    out = compose(
        cache,
        match.tile_idx,
        grid,
        target_lum=match.target_features[:, F.SL_MEAN],
        lum_correction=lum_correction,
        render_mode=render_mode,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.save(output_path)
    timings["compose_s"] = time.perf_counter() - t0

    frame = {
        "frame": 0,
        "timestamp_ms": 0,
        "assignment_sha256": match.assignment_hash(library.ids),
        "metrics": match.metrics,
        "cells": manifest.frame_cells(library, grid, match),
    }
    m = manifest.build_manifest(
        library=library,
        grid=grid,
        cfg=cfg,
        frames=[frame],
        target={
            "file_name": input_path.name,
            "file_sha256": manifest.sha256_file(input_path),
            "canvas_pixels_sha256": manifest.sha256_pixels(canvas),
            "fit": fit,
            "luminance_range_mapped_to": list(lum_range)
            if cfg.luminance_mapping == "library"
            else None,
        },
        output={
            "file_name": output_path.name,
            "pixels_sha256": manifest.sha256_pixels(out),
            "luminance_correction": lum_correction,
            "render_mode": render_mode,
        },
        tile_indices=match.tile_idx,
        extra={"timings_s": {k: round(v, 4) for k, v in timings.items()}},
    )
    if write_extras:
        stem = output_path.with_suffix("")
        manifest.write_json(m, stem.with_name(stem.name + ".manifest.json"))
        manifest.write_csv(m, stem.with_name(stem.name + ".assignments.csv"))
        uniq = list(dict.fromkeys(int(i) for i in match.tile_idx))
        contact_sheet(cache, uniq).save(stem.with_name(stem.name + ".contact-sheet.png"))
        side = Image.new("RGB", (size[0] * 2, size[1]))
        side.paste(canvas, (0, 0))
        side.paste(out, (size[0], 0))
        side.resize((size[0], size[1] // 2), Image.Resampling.LANCZOS).save(
            stem.with_name(stem.name + ".comparison.png")
        )
    log.info("mosaic written: %s %s", output_path.name, match.metrics)
    return m


def library_stats(library: Library) -> dict:
    tiles = library.tiles
    lum = library.features[:, F.SL_MEAN]
    per_area: dict[str, int] = {}
    for t in tiles:
        for a in t["planning_areas"]:
            per_area[a] = per_area.get(a, 0) + 1
    per_source: dict[str, int] = {}
    for t in tiles:
        per_source[t["source_id"]] = per_source.get(t["source_id"], 0) + 1
    area_km2 = sum(t["footprint_w_m"] * t["footprint_h_m"] for t in tiles) / 1e6
    hist, edges = np.histogram(lum, bins=10, range=(0, 1))
    return {
        "library": library.info["name"],
        "accepted_tiles": len(tiles),
        "rejected_tiles": library.info["rejected_tiles"],
        "reject_reasons": library.info["reject_reasons"],
        "footprint_area_km2": round(area_km2, 1),
        "footprint_m": [library.info["tiling"]["tile_w_m"], library.info["tiling"]["tile_h_m"]],
        "source_gsd_m": sorted({t["source_gsd_m"] for t in tiles}),
        "tiles_per_source": per_source,
        "planning_areas_with_tiles": len(per_area),
        "tiles_per_planning_area": dict(sorted(per_area.items())),
        "mean_luminance_percentiles": {
            p: round(float(np.percentile(lum, p)), 4) for p in (0, 2, 10, 50, 90, 98, 100)
        }
        if len(lum)
        else {},
        "mean_luminance_histogram": {
            f"{edges[i]:.1f}-{edges[i + 1]:.1f}": int(hist[i]) for i in range(len(hist))
        },
        "water_dominated_tiles": sum(t["water_ratio"] > 0.5 for t in tiles),
        "synthetic": library.info.get("synthetic", False),
    }
