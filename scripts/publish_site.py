"""Copy a geomosaic render into site/public/media/ for the showcase Worker.

    python scripts/publish_site.py output/geo/clip.mp4 --stills output/geo/stills
    cd site && npx wrangler deploy

A geomosaic that changes every window every frame needs a high bitrate, and Workers static
assets cap each file at 25 MiB. So each video (the monitor version and the clean mosaic) is
encoded once at full quality as a *fragmented* MP4 with audio and cut into byte parts under
20 MiB; the page appends the parts to a MediaSource (ManagedMediaSource on iOS), no library.
A smaller single-file MP4 that fits the limit is the fallback for browsers without either.
Stills are the ``*_strip.jpg`` files written by ``sgs geomosaic --stills``.
Nothing here is committed: site/public/media/ is git-ignored.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

LIMIT = 24 * 1024 * 1024  # under the 25 MiB per-file asset limit, with headroom
PART = 20 * 1024 * 1024
SITE_MEDIA = Path(__file__).resolve().parent.parent / "site" / "public" / "media"
PROFILES = {"High": "64", "Main": "4d", "Constrained Baseline": "42", "Baseline": "42"}


def _ffmpeg(src: Path, dst: Path, crf: int, extra: list[str]) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-c:v", "libx264", "-crf", str(crf),
         "-preset", "slow", "-pix_fmt", "yuv420p", "-g", "60", "-c:a", "aac", "-b:a", "160k",
         *extra, str(dst)],
        check=True,
    )  # fmt: skip
    return dst


def mime(path: Path) -> str:
    """MediaSource type string, e.g. video/mp4; codecs="avc1.640028, mp4a.40.2"."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=profile,level", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    s = json.loads(out)["streams"][0]
    codec = f"avc1.{PROFILES.get(s['profile'], '64')}00{int(s['level']):02x}"
    return f'video/mp4; codecs="{codec}, mp4a.40.2"'


def publish_video(src: Path, name: str, crf: int) -> dict:
    """Full-quality fragmented parts plus a size-limited progressive fallback."""
    for old in SITE_MEDIA.glob(f"{name}.*"):
        old.unlink()
    frag = _ffmpeg(
        src,
        SITE_MEDIA / f"{name}.frag.mp4",
        crf,
        ["-movflags", "+frag_keyframe+empty_moov+default_base_moof"],
    )
    data = frag.read_bytes()
    parts = []
    for i in range(0, len(data), PART):
        part = SITE_MEDIA / f"{name}.part{i // PART}.m4s"
        part.write_bytes(data[i : i + PART])
        parts.append(part.name)
    spec = {"mime": mime(frag), "parts": parts, "bytes": len(data)}
    frag.unlink()
    fb_crf = crf + 4
    while True:
        fb = _ffmpeg(src, SITE_MEDIA / f"{name}.mp4", fb_crf, ["-movflags", "+faststart"])
        if fb.stat().st_size <= LIMIT:
            break
        fb_crf += 2
    spec["fallback"] = fb.name
    print(
        f"{name}: {len(data) / 2**20:.1f} MiB in {len(parts)} parts (crf {crf}); "
        f"fallback crf {fb_crf}, {fb.stat().st_size / 2**20:.1f} MiB"
    )
    return spec


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("clip", type=Path, help="geomosaic .mp4 written by `sgs geomosaic`")
    p.add_argument("--stills", type=Path, help="directory written by `sgs geomosaic --stills`")
    p.add_argument("--crf", type=int, default=21)
    args = p.parse_args()

    SITE_MEDIA.mkdir(parents=True, exist_ok=True)
    stem = args.clip.with_suffix("")
    manifest = json.loads(stem.with_name(stem.name + ".manifest.json").read_text())
    videos = {}
    monitor = stem.with_name(stem.name + ".monitor.mp4")
    if monitor.exists():
        videos["monitor"] = publish_video(monitor, "monitor", args.crf)
        shutil.copyfile(stem.with_name(stem.name + ".monitor.jpg"), SITE_MEDIA / "poster.jpg")
    else:
        shutil.copyfile(args.clip.with_suffix(".poster.jpg"), SITE_MEDIA / "poster.jpg")
    videos["clean"] = publish_video(args.clip, "clean", args.crf)
    shutil.copyfile(args.clip.with_suffix(".poster.jpg"), SITE_MEDIA / "poster-clean.jpg")

    s = manifest["summary"]
    t = manifest["target"]
    w, h = manifest["output"]["size"]
    a, _, b = str(t["fps"]).partition("/")
    fps = float(a) / float(b or 1)
    audio = manifest["output"].get("audio")
    summary = {
        **s,
        "candidates": sum(v["candidates"] for v in manifest["window_sets"].values()),
        "dates": sorted({r["date"] for r in manifest["scenes"]}),
        "places": len({r.get("place") for r in manifest["windows"] if r.get("place")}),
        "clip": f"{t['frame_count'] / fps:.0f} s clip · {w} × {h} mosaic · {fps:.0f} fps"
        + (" · with audio" if audio else " · no audio"),
        "engine": manifest["engine"],
        "fresh": manifest["config"].get("fresh", False),
        "videos": videos,
        "stills": [],
    }
    if args.stills:
        for old in SITE_MEDIA.glob("*_strip.jpg"):
            old.unlink()
        for strip in sorted(args.stills.glob("*_strip.jpg")):
            m = json.loads(
                strip.with_name(strip.name.replace("_strip.jpg", ".manifest.json")).read_text()
            )
            f = m["frames"][0]
            shutil.copyfile(strip, SITE_MEDIA / strip.name)
            summary["stills"].append({"file": strip.name, "frame": f["frame"], **f["metrics"]})
        summary["stills"].sort(key=lambda r: r["frame"])
    (SITE_MEDIA / "summary.json").write_text(json.dumps(summary, indent=1))
    for stale in ("geomosaic.mp4", "comparison.mp4"):
        (SITE_MEDIA / stale).unlink(missing_ok=True)
    print(f"site media ready in {SITE_MEDIA}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
