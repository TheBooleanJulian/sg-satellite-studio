"""Animation ingestion: fetch (optional), probe and frame extraction with FFmpeg (spec section 9).

* ``fetch_video`` downloads a URL with **yt-dlp**, an optional external tool that is not a
  Python dependency of this project. Source media stays local and git-ignored. You are
  responsible for having the rights to use it.
* ``probe`` wraps ffprobe.
* ``extract_frames`` decodes at a chosen output frame rate and records the exact timestamp of
  every processed frame, so the final video can be rebuilt with correct timing.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

EXTRACT_VERSION = "extract-v1"
SUPPORTED_SUFFIXES = {".mp4", ".mov", ".webm", ".gif", ".mkv"}


def animations_dir() -> Path:
    return config.source_dir() / "animations"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _require(tool: str) -> str:
    exe = shutil.which(tool)
    if not exe:
        raise FileNotFoundError(f"{tool} not found on PATH; install FFmpeg (ffmpeg + ffprobe)")
    return exe


def ytdlp_command() -> list[str]:
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    try:
        import yt_dlp  # noqa: F401

        return [sys.executable, "-m", "yt_dlp"]
    except ImportError as exc:
        raise FileNotFoundError(
            "yt-dlp is needed to fetch videos from a URL (pip install yt-dlp), "
            "or pass a local file to extract-frames"
        ) from exc


def fetch_video(url: str, name: str, *, max_height: int = 720) -> dict:
    """Download ``url`` to data/source/animations/<name>/source.mp4 and record its provenance."""
    dest = animations_dir() / name
    dest.mkdir(parents=True, exist_ok=True)
    cmd = ytdlp_command()
    fmt = f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/b[height<={max_height}][ext=mp4]/b"
    args = [
        *cmd,
        "--no-playlist",
        "-f",
        fmt,
        "--merge-output-format",
        "mp4",
        "--write-info-json",
        "--force-overwrites",
        "-o",
        str(dest / "source.%(ext)s"),
        url,
    ]
    log.info("fetching %s", url)
    subprocess.run(args, check=True)
    video = dest / "source.mp4"
    if not video.exists():
        raise FileNotFoundError(f"download finished but {video.name} is missing")
    info_path = dest / "source.info.json"
    info = json.loads(info_path.read_text(encoding="utf-8")) if info_path.exists() else {}
    version = subprocess.run([*cmd, "--version"], capture_output=True, text=True).stdout.strip()
    record = {
        "url": url,
        "id": info.get("id"),
        "title": info.get("title"),
        "uploader": info.get("uploader"),
        "upload_date": info.get("upload_date"),
        "duration_s": info.get("duration"),
        "licence": info.get("license") or "unknown: the user is responsible for usage rights",
        "format": info.get("format"),
        "fetched_with": f"yt-dlp {version}",
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "file_name": video.name,
        "sha256": _sha256(video),
    }
    info_path.unlink(missing_ok=True)  # the full dump is large; keep only the fields above
    (dest / "source.json").write_text(json.dumps(record, indent=2))
    return record


def probe(path: Path) -> dict:
    """Video/audio stream facts from ffprobe."""
    out = subprocess.run(
        [
            _require("ffprobe"),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise ValueError(f"{path.name}: no video stream")
    rate = v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"
    fps = float(Fraction(rate)) if rate != "0/0" else None
    return {
        "width": int(v["width"]),
        "height": int(v["height"]),
        "fps": fps,
        "fps_fraction": rate,
        "codec": v.get("codec_name"),
        "duration_s": float(data["format"].get("duration", v.get("duration", 0)) or 0),
        "nb_frames": int(v["nb_frames"]) if v.get("nb_frames", "").isdigit() else None,
        "has_audio": any(s["codec_type"] == "audio" for s in data["streams"]),
        "format": data["format"].get("format_name"),
    }


def extract_frames(
    src: Path,
    out_dir: Path,
    *,
    fps: float | None = None,
    start: float = 0.0,
    duration: float | None = None,
    width: int | None = None,
) -> dict:
    """Decode ``src`` to PNG frames at ``fps`` (default: source rate) and write frames.json.

    Frame n has timestamp ``start + n / fps``. Re-running replaces earlier frames, so retries
    never leave duplicates.
    """
    if src.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ValueError(f"unsupported input {src.suffix}; use one of {sorted(SUPPORTED_SUFFIXES)}")
    info = probe(src)
    rate = Fraction(str(fps)) if fps else Fraction(info["fps_fraction"])
    if rate <= 0:
        raise ValueError("could not determine a frame rate; pass --fps")
    if out_dir.exists():
        for f in out_dir.glob("frame_*.png"):
            f.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    vf = f"fps={rate.numerator}/{rate.denominator}"
    if width:
        vf += f",scale={width}:-2:flags=area"
    args = [_require("ffmpeg"), "-v", "error", "-y", "-ss", f"{start:.3f}", "-i", str(src)]
    if duration is not None:
        args += ["-t", f"{duration:.3f}"]
    args += ["-vf", vf, "-start_number", "0", str(out_dir / "frame_%06d.png")]
    log.info("extracting frames: %s", " ".join(args[1:]))
    subprocess.run(args, check=True)
    files = sorted(out_dir.glob("frame_*.png"))
    if not files:
        raise ValueError("no frames were extracted; check --start/--duration")
    frames = [
        {
            "frame": n,
            "timestamp_ms": round((start + n / rate) * 1000, 3),
            "file": f.name,
            "sha256": _sha256(f),
        }
        for n, f in enumerate(files)
    ]
    record = {
        "extract_version": EXTRACT_VERSION,
        "source_file": src.name,
        "source_sha256": _sha256(src),
        "source_probe": info,
        "output_fps": str(rate),
        "start_s": start,
        "duration_s": duration,
        "scaled_width": width,
        "frame_count": len(frames),
        "extracted_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "frames": frames,
    }
    (out_dir / "frames.json").write_text(json.dumps(record, indent=1))
    return record


# -- encoding ----------------------------------------------------------------------------
def open_encoder(
    out: Path,
    size: tuple[int, int],
    fps: str,
    *,
    audio: Path | None = None,
    audio_start_s: float = 0.0,
    audio_duration_s: float | None = None,
    codec: str = "libx264",
    crf: int = 18,
) -> subprocess.Popen:
    """Start FFmpeg reading raw RGB24 frames on stdin; write the frames, then ``close_encoder``.

    ``fps`` is a fraction string such as "30" or "30000/1001". Audio, when given, is cut from
    ``audio`` at the same start time and duration as the rendered frames.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    args = [_require("ffmpeg"), "-v", "error", "-y"]
    args += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", fps, "-i", "-"]
    if audio is not None:
        args += ["-ss", f"{audio_start_s:.3f}"]
        if audio_duration_s is not None:
            args += ["-t", f"{audio_duration_s:.3f}"]
        args += ["-i", str(audio), "-map", "0:v", "-map", "1:a?", "-c:a", "aac", "-b:a", "160k"]
    args += ["-c:v", codec, "-crf", str(crf), "-preset", "medium", "-pix_fmt", "yuv420p"]
    args += ["-movflags", "+faststart", str(out)]
    log.info("encoding: %s", " ".join(args[1:]))
    return subprocess.Popen(args, stdin=subprocess.PIPE)


def close_encoder(proc: subprocess.Popen) -> None:
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg exited with code {proc.returncode}")


def comparison_video(
    mosaic: Path,
    frames_dir: Path,
    first_frame: int,
    fps: str,
    out: Path,
    *,
    half: tuple[int, int] = (960, 540),
    codec: str = "libx264",
) -> Path:
    """Source frames (left, letterboxed) beside the mosaic (right), with the mosaic's audio."""
    w, h = half
    fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    args = [_require("ffmpeg"), "-v", "error", "-y", "-i", str(mosaic)]
    args += ["-framerate", fps, "-start_number", str(first_frame)]
    args += ["-i", str(frames_dir / "frame_%06d.png")]
    args += [
        "-filter_complex",
        f"[1:v]{fit}[s];[0:v]scale={w}:{h}[m];[s][m]hstack=inputs=2,format=yuv420p[v]",
        "-map",
        "[v]",
        "-map",
        "0:a?",
        "-c:a",
        "copy",
        "-c:v",
        codec,
        "-crf",
        "20",
        "-shortest",
        "-movflags",
        "+faststart",
        str(out),
    ]
    subprocess.run(args, check=True)
    return out
