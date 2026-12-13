"""Animated photomosaics: match a frame sequence and render it to video (spec sections 9-11).

Temporal stability comes from *sticky cells*. A cell keeps its tile until its target has changed
by more than ``sticky`` since that tile was chosen (the cell's anchor). Only changed cells are
re-matched, against the tiles (or locations) not held by unchanged cells, so the frame stays
unique. Static regions never flicker, and matching cost scales with motion, not frame size.
``sticky=None`` re-solves every cell every frame (use the ``temporal`` weight to damp flicker).

Change is measured on the 4x3 layout blocks of each cell, in the 0..1 target luma scale: the
largest block change. 0.08 means one block got 8% brighter or darker.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from . import features as F
from . import manifest, matching, video
from .composition import Grid, _crop_to_aspect, cell_patches, fit_to_canvas
from .library import Library

log = logging.getLogger(__name__)

ANIMATION_VERSION = "anim-v1"
MANIFEST_SCHEMA = "sgs-animation-manifest/1"
TARGET_CHANGE_EPS = 0.02  # a cell's target "changed" since the previous frame above this


@dataclass
class StepResult:
    tile_idx: np.ndarray
    cost: np.ndarray
    target_features: np.ndarray
    rematched: np.ndarray  # bool per cell: matched this frame
    metrics: dict


class SequenceMatcher:
    """Frame-by-frame matcher with sticky cells, reuse and temporal terms. Deterministic."""

    def __init__(self, library: Library, cfg: matching.MatchConfig, *, sticky: float | None):
        self.lib = library
        self.cfg = cfg
        self.sticky = sticky
        self.lum_range = matching.luminance_range(library.features, cfg.mapping_percentiles)
        self.scale = (
            self.lum_range[1] - self.lum_range[0] if cfg.luminance_mapping == "library" else 1.0
        )
        self.base_penalty = matching.tile_quality_penalty(library.tiles, cfg.weights)
        self.ctx = library.context()
        self.groups = self.ctx.groups if cfg.unique_by == "location" else None
        self.mapped = self.lum_range if cfg.luminance_mapping == "library" else None
        self.usage = np.zeros(len(library.ids))
        self.idx: np.ndarray | None = None
        self.anchor: np.ndarray | None = None  # layout features when each cell's tile was chosen
        self.prev_layout: np.ndarray | None = None

    def _features(self, patches: np.ndarray) -> np.ndarray:
        if self.cfg.luminance_mapping == "library":
            patches = matching.map_luminance(patches, *self.lum_range)
        return F.features_from_patches(patches)

    def _change(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        return np.abs(a - b).max(axis=1) / self.scale

    def step(self, patches: np.ndarray) -> StepResult:
        w = self.cfg.weights
        tf = self._features(patches)
        layout = tf[:, F.SL_LAYOUT]
        n = tf.shape[0]
        if self.idx is None or self.sticky is None:
            todo = np.ones(n, dtype=bool)
        else:
            todo = self._change(layout, self.anchor) > self.sticky
        new_idx = self.idx.copy() if self.idx is not None else np.zeros(n, dtype=int)
        cost = np.zeros(n)
        cells = np.flatnonzero(todo)
        if cells.size:
            penalty = self.base_penalty
            if w.reuse:
                penalty = penalty + w.reuse * np.log1p(self.usage)
            sub = matching.cost_matrix(tf[cells], self.lib.features, w, tile_penalty=penalty)
            wc = matching.water_cost(matching.brightness(tf[cells], self.mapped), self.ctx, w)
            if wc is not None:
                sub += wc
            if self.idx is not None and w.temporal:
                sub[np.arange(cells.size), self.idx[cells]] -= w.temporal
            excluded = None
            held = self.idx[~todo] if cells.size < n else None
            if self.cfg.duplicates == "forbid" and held is not None:
                if self.groups is not None:
                    excluded = np.isin(self.groups, self.groups[held])
                else:
                    excluded = np.zeros(len(self.lib.ids), dtype=bool)
                    excluded[held] = True
            chosen = matching.spread_solve(sub, self.cfg, self.ctx, fixed=held, excluded=excluded)
            new_idx[cells] = chosen
            cost[cells] = sub[np.arange(cells.size), chosen]
        kept = np.flatnonzero(~todo)
        if kept.size:
            cost[kept] = (
                matching.pair_cost(tf[kept], self.lib.features[new_idx[kept]], w)
                + self.base_penalty[new_idx[kept]]
                + w.water
                * matching.brightness(tf[kept], self.mapped)
                * self.ctx.water[new_idx[kept]]
            )

        tile_changed = np.ones(n, dtype=bool) if self.idx is None else new_idx != self.idx
        target_changed = (
            np.ones(n, dtype=bool)
            if self.prev_layout is None
            else self._change(layout, self.prev_layout) > TARGET_CHANGE_EPS
        )
        np.add.at(self.usage, new_idx[tile_changed], 1)
        if self.anchor is None:
            self.anchor = layout.copy()
        else:
            self.anchor[todo] = layout[todo]
        self.idx, self.prev_layout = new_idx, layout

        metrics = matching.frame_metrics(tf, self.lib.features[new_idx], cost)
        metrics |= matching.spread_metrics(new_idx, self.ctx, self.cfg.spread_radius_m)
        metrics |= {
            "rematched_cells": int(todo.sum()),
            "tile_changes": int(tile_changed.sum()),
            "target_changed_cells": int(target_changed.sum()),
            "unwarranted_tile_changes": int((tile_changed & ~target_changed).sum()),
        }
        return StepResult(new_idx, cost, tf, todo, metrics)


class IncrementalCompositor:
    """Keeps the previous output frame and repaints only cells whose tile changed."""

    def __init__(self, library: Library, grid: Grid, render_mode: str = "colour"):
        self.lib, self.grid, self.render_mode = library, grid, render_mode
        self.boxes = grid.boxes()
        self.frame = Image.new("RGB", (grid.width, grid.height))
        self.shown: np.ndarray | None = None
        self._cache: dict[tuple[int, int, int], Image.Image] = {}

    def _tile(self, i: int, w: int, h: int) -> Image.Image:
        key = (i, w, h)
        if key not in self._cache:
            img = _crop_to_aspect(self.lib.tile_image(i), w / h)
            img = img.resize((w, h), Image.Resampling.LANCZOS)
            if self.render_mode == "grayscale":
                img = img.convert("L").convert("RGB")
            self._cache[key] = img
        return self._cache[key]

    def render(self, tile_idx: np.ndarray) -> Image.Image:
        for c, (x0, y0, x1, y1) in enumerate(self.boxes):
            i = int(tile_idx[c])
            if self.shown is None or self.shown[c] != i:
                self.frame.paste(self._tile(i, x1 - x0, y1 - y0), (x0, y0))
        self.shown = tile_idx.copy()
        return self.frame


def _frame_list(frames_dir: Path, start: int, count: int | None) -> tuple[dict, list[dict]]:
    record = json.loads((frames_dir / "frames.json").read_text())
    frames = record["frames"][start : None if count is None else start + count]
    if not frames:
        raise ValueError(f"no frames from index {start} in {frames_dir}")
    return record, frames


def render_animation(
    library: Library,
    frames_dir: Path,
    output: Path,
    *,
    start: int = 0,
    count: int | None = None,
    grid_cr: tuple[int, int] = (32, 32),
    size: tuple[int, int] = (1920, 1080),
    fit: str = "pad",
    cfg: matching.MatchConfig | None = None,
    sticky: float | None = 0.08,
    render_mode: str = "colour",
    audio: Path | None = None,
    comparison: bool = True,
    codec: str = "libx264",
    crf: int = 18,
) -> dict:
    """Match and render frames ``start``..``start+count`` of an extracted sequence to ``output``.

    Writes ``output`` (mp4), ``<stem>.manifest.json`` and, if ``comparison``, a side-by-side
    ``<stem>.comparison.mp4``. Audio is cut to the rendered time span.
    """
    cfg = cfg or matching.MatchConfig()
    record, frames = _frame_list(frames_dir, start, count)
    fps = record["output_fps"]
    grid = Grid(grid_cr[0], grid_cr[1], size[0], size[1])
    matcher = SequenceMatcher(library, cfg, sticky=sticky)
    comp = IncrementalCompositor(library, grid, render_mode)
    t_start = frames[0]["timestamp_ms"] / 1000
    t_dur = len(frames) / float(eval_fraction(fps))
    enc = video.open_encoder(
        output,
        size,
        fps,
        audio=audio,
        audio_start_s=t_start,
        audio_duration_s=t_dur,
        codec=codec,
        crf=crf,
    )
    tiles_used: dict[int, int] = {}  # library index -> manifest tile-table index
    out_frames = []
    totals = {"target_s": 0.0, "match_s": 0.0, "compose_s": 0.0}
    try:
        for k, fr in enumerate(frames):
            t0 = time.perf_counter()
            canvas = fit_to_canvas(Image.open(frames_dir / fr["file"]), size, fit)
            patches = cell_patches(canvas, grid)
            t1 = time.perf_counter()
            res = matcher.step(patches)
            t2 = time.perf_counter()
            img = comp.render(res.tile_idx)
            enc.stdin.write(img.tobytes())
            t3 = time.perf_counter()
            totals["target_s"] += t1 - t0
            totals["match_s"] += t2 - t1
            totals["compose_s"] += t3 - t2
            out_frames.append(
                {
                    "frame": fr["frame"],
                    "timestamp_ms": fr["timestamp_ms"],
                    "source_frame_sha256": fr["sha256"],
                    "tiles": [tiles_used.setdefault(int(i), len(tiles_used)) for i in res.tile_idx],
                    "metrics": {
                        k2: (round(v, 5) if isinstance(v, float) else v)
                        for k2, v in res.metrics.items()
                    },
                    "match_s": round(t2 - t1, 4),
                }
            )
            if k % 50 == 0 or k == len(frames) - 1:
                log.info(
                    "frame %d/%d (src %d): rematched %d, match %.2fs",
                    k + 1,
                    len(frames),
                    fr["frame"],
                    res.metrics["rematched_cells"],
                    t2 - t1,
                )
    finally:
        video.close_encoder(enc)

    order = sorted(tiles_used, key=tiles_used.get)
    stem = output.with_suffix("")
    summary = _summary(out_frames, len(order), totals)
    m = manifest.build_manifest(
        library=library,
        grid=grid,
        cfg=cfg,
        frames=out_frames,
        target={
            "frames_dir": frames_dir.name,
            "source_file": record["source_file"],
            "source_sha256": record["source_sha256"],
            "fps": fps,
            "first_frame": frames[0]["frame"],
            "frame_count": len(frames),
            "fit": fit,
            "luminance_range_mapped_to": list(matcher.lum_range)
            if cfg.luminance_mapping == "library"
            else None,
        },
        output={
            "file_name": output.name,
            "render_mode": render_mode,
            "codec": codec,
            "crf": crf,
            "audio": audio.name if audio else None,
        },
        tile_indices=order,
        extra={
            "animation": {"version": ANIMATION_VERSION, "sticky": sticky},
            "summary": summary,
            "tile_table": [_tile_row(library, i) for i in order],
        },
    )
    m["schema"] = MANIFEST_SCHEMA
    manifest.write_json(m, stem.with_name(stem.name + ".manifest.json"))
    if comparison:
        video.comparison_video(
            output,
            frames_dir,
            frames[0]["frame"],
            fps,
            stem.with_name(stem.name + ".comparison.mp4"),
        )
    log.info("animation written: %s %s", output.name, summary)
    return m


def eval_fraction(text: str) -> float:
    a, _, b = str(text).partition("/")
    return float(a) / float(b or 1)


def _tile_row(library: Library, i: int) -> dict:
    t = library.tiles[i]
    src = library.sources[t["source_id"]]
    return {
        "tile_id": t["id"],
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
    }


def _summary(frames: list[dict], distinct_tiles: int, totals: dict) -> dict:
    def mean(key):
        vals = [f["metrics"][key] for f in frames if f["metrics"].get(key) is not None]
        return round(float(np.mean(vals)), 4) if vals else None

    n = len(frames)
    rest = frames[1:] or frames
    return {
        "frames": n,
        "distinct_tiles": distinct_tiles,
        "mean_layout_correlation": mean("layout_correlation"),
        "mean_abs_luminance_error": mean("mean_abs_luminance_error"),
        "mean_rematched_cells": mean("rematched_cells"),
        "mean_repeated_place_cells": mean("repeated_place_cells"),
        "mean_neighbours_within_radius": mean("mean_neighbours_within_radius"),
        "mean_planning_areas_used": mean("planning_areas_used"),
        # flicker: tile changes per frame after the first, and those where the target didn't move
        "mean_tile_changes": round(float(np.mean([f["metrics"]["tile_changes"] for f in rest])), 2),
        "mean_target_changed_cells": round(
            float(np.mean([f["metrics"]["target_changed_cells"] for f in rest])), 2
        ),
        "mean_unwarranted_tile_changes": round(
            float(np.mean([f["metrics"]["unwarranted_tile_changes"] for f in rest])), 2
        ),
        "timings_s": {k: round(v, 2) for k, v in totals.items()},
        "seconds_per_frame": round(sum(totals.values()) / n, 4),
    }
