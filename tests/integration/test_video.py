"""Frame extraction with FFmpeg on a tiny generated clip (skipped when FFmpeg is missing)."""

import json
import shutil
import subprocess

import pytest

from sg_satellite import video

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x120:rate=25:duration=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    return path


def test_probe(clip):
    info = video.probe(clip)
    assert (info["width"], info["height"]) == (160, 120)
    assert info["fps"] == pytest.approx(25)
    assert info["has_audio"] and info["duration_s"] == pytest.approx(2, abs=0.1)


def test_extract_frames_timestamps_and_idempotence(clip, tmp_path):
    out = tmp_path / "frames"
    rec = video.extract_frames(clip, out, fps=5, start=0.4, duration=1.0, width=80)
    assert rec["frame_count"] == 5
    assert [f["timestamp_ms"] for f in rec["frames"]] == [400, 600, 800, 1000, 1200]
    assert json.loads((out / "frames.json").read_text())["source_sha256"] == rec["source_sha256"]
    from PIL import Image

    assert Image.open(out / "frame_000000.png").size == (80, 60)
    rec2 = video.extract_frames(clip, out, fps=5, start=0.4, duration=0.6)
    assert rec2["frame_count"] == 3 and len(list(out.glob("frame_*.png"))) == 3  # no leftovers


def test_source_rate_default_and_bad_suffix(clip, tmp_path):
    rec = video.extract_frames(clip, tmp_path / "f", duration=0.4)
    assert rec["output_fps"] == "25" and rec["frame_count"] == 10
    with pytest.raises(ValueError, match="unsupported"):
        video.extract_frames(tmp_path / "x.txt", tmp_path / "g")


def test_fetch_video_records_provenance(monkeypatch, data_dir):
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, stdout="2026.01.01\n")
        dest = data_dir / "source" / "animations" / "demo"
        (dest / "source.mp4").write_bytes(b"fake video bytes")
        (dest / "source.info.json").write_text(json.dumps({"id": "abc", "title": "Demo"}))
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(video, "ytdlp_command", lambda: ["yt-dlp"])
    monkeypatch.setattr(video.subprocess, "run", fake_run)
    rec = video.fetch_video("https://example.invalid/watch?v=abc", "demo")
    assert rec["id"] == "abc" and rec["fetched_with"] == "yt-dlp 2026.01.01"
    assert "--no-playlist" in calls[0] and calls[0][-1].endswith("v=abc")
    assert "responsible" in rec["licence"]
    assert not (data_dir / "source" / "animations" / "demo" / "source.info.json").exists()
