"""Animated mosaics on the synthetic fixture: sticky cells, uniqueness, and the video render."""

import json
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image, ImageDraw

from sg_satellite import matching, video
from sg_satellite.animation import SequenceMatcher, render_animation
from sg_satellite.composition import Grid, cell_patches, fit_to_canvas
from sg_satellite.library import Library, TilingConfig, build_library

GRID = Grid(4, 4, 320, 180)


@pytest.fixture
def rot_library(fixture_library, data_dir):
    scene = data_dir / "processed" / "scenes" / "FIXTURE_7"
    cfg = TilingConfig(tile_w_m=480, tile_h_m=270, cloud_buffer_m=50, rotations=(0, 90, 180))
    build_library("rot", [scene], cfg, boundary_path=data_dir / "boundaries" / "fixture.geojson")
    return Library.load("rot")


def _frame(x: int) -> Image.Image:
    """Black frame with a white disc whose left edge is at ``x`` (synthetic target)."""
    img = Image.new("RGB", (320, 180))
    ImageDraw.Draw(img).ellipse((x, 50, x + 50, 100), fill=(255, 255, 255))
    return img


def _patches(img):
    return cell_patches(fit_to_canvas(img, (320, 180)), GRID)


def test_location_groups_join_rotations_of_one_place(rot_library, fixture_library):
    groups = rot_library.location_groups()
    base = Library.load(fixture_library[0])
    assert len(np.unique(groups)) == len(base.ids)
    by_place: dict[int, set] = {}
    for g, t in zip(groups, rot_library.tiles, strict=True):
        by_place.setdefault(int(g), set()).add((t["grid_x"], t["grid_y"]))
    assert all(len(v) == 1 for v in by_place.values())


@pytest.mark.parametrize("unique_by", ["tile", "location"])
def test_sticky_cells_rematch_only_what_changed(rot_library, unique_by):
    cfg = matching.MatchConfig(unique_by=unique_by)
    m = SequenceMatcher(rot_library, cfg, sticky=0.08)
    groups = rot_library.location_groups()
    first = m.step(_patches(_frame(10)))
    assert first.metrics["rematched_cells"] == 16

    same = m.step(_patches(_frame(10)))
    assert same.metrics["rematched_cells"] == 0 and same.metrics["tile_changes"] == 0
    np.testing.assert_array_equal(same.tile_idx, first.tile_idx)

    moved = m.step(_patches(_frame(170)))
    assert 0 < moved.metrics["rematched_cells"] < 16
    assert moved.metrics["unwarranted_tile_changes"] == 0
    kept = ~moved.rematched
    np.testing.assert_array_equal(moved.tile_idx[kept], first.tile_idx[kept])
    keys = groups[moved.tile_idx] if unique_by == "location" else moved.tile_idx
    assert len(set(keys.tolist())) == 16  # still unique across kept and re-matched cells


def test_sticky_off_rematches_every_cell(rot_library):
    m = SequenceMatcher(rot_library, matching.MatchConfig(), sticky=None)
    m.step(_patches(_frame(10)))
    assert m.step(_patches(_frame(10))).metrics["rematched_cells"] == 16


def test_sequence_matching_is_deterministic(rot_library):
    runs = []
    for _ in range(2):
        m = SequenceMatcher(rot_library, matching.MatchConfig(), sticky=0.08)
        runs.append([m.step(_patches(_frame(x))).tile_idx.tolist() for x in (20, 60, 100)])
    assert runs[0] == runs[1]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_render_animation_writes_video_manifest_and_comparison(rot_library, tmp_path):
    src = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "testsrc=size=160x120:rate=10:duration=1", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=1", "-shortest", "-pix_fmt", "yuv420p", str(src)],
        check=True,
    )  # fmt: skip
    frames_dir = tmp_path / "frames"
    video.extract_frames(src, frames_dir)
    out = tmp_path / "out" / "anim.mp4"
    m = render_animation(
        rot_library, frames_dir, out, start=2, count=5, grid_cr=(4, 4), size=(320, 180),
        audio=src,
    )  # fmt: skip
    info = video.probe(out)
    assert (info["width"], info["height"]) == (320, 180) and info["has_audio"]
    assert info["nb_frames"] == 5
    assert (tmp_path / "out" / "anim.comparison.mp4").exists()
    saved = json.loads((tmp_path / "out" / "anim.manifest.json").read_text())
    assert saved["schema"] == "sgs-animation-manifest/1"
    assert [f["frame"] for f in saved["frames"]] == [2, 3, 4, 5, 6]
    assert saved["frames"][0]["timestamp_ms"] == pytest.approx(200)
    table = saved["tile_table"]
    for f in saved["frames"]:
        assert len(f["tiles"]) == 16 and max(f["tiles"]) < len(table)
    assert all(t["scene_identifier"] and t["bounds_wkt"] for t in table)
    assert m["summary"]["frames"] == 5
