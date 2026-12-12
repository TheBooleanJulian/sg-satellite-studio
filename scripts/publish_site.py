"""Publish a geomosaic render to the showcase Worker: videos to R2, the rest to site/public/media/.

    python scripts/publish_site.py output/geo/clip.mp4 --stills output/geo/stills
    cd site && npx wrangler deploy

A geomosaic that changes every window every frame needs a high bitrate, far above the 25 MiB
per-file limit of Workers static assets. So each video (the monitor version and the clean
mosaic) is encoded once at full quality as a progressive (faststart) MP4 with audio and
uploaded to the R2 bucket ``sg-satellite-studio-media`` with ``wrangler r2 object put``; the
Worker serves ``/media/*.mp4`` from R2 with byte ranges, so the page uses a plain <video>.
A video over wrangler's 300 MB upload limit (a full-length render) is stored as byte parts
``<name>.mp4.partNNN`` plus an index ``<name>.mp4.parts.json``; the Worker joins the parts
for each range request, so the page still sees one MP4.
Posters, stills and summary.json stay static assets. Nothing here is committed:
site/public/media/ is git-ignored. ``--no-upload`` encodes without uploading.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
SITE_MEDIA = SITE / "public" / "media"
BUCKET = "sg-satellite-studio-media"
WRANGLER_MAX = 300 * 1000 * 1000  # `wrangler r2 object put` upload limit
PART = 256 * 1024 * 1024  # part size for bigger videos; the index records it for the Worker


def encode(src: Path, dst: Path, crf: int) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-c:v", "libx264", "-crf", str(crf),
         "-preset", "slow", "-pix_fmt", "yuv420p", "-g", "60", "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(dst)],
        check=True,
    )  # fmt: skip
    return dst


def wrangler_r2(args: str, check: bool = True) -> None:
    subprocess.run(
        f"npx --yes wrangler@4 r2 object {args} --remote",
        shell=True,  # npx is a .cmd on Windows
        cwd=SITE,
        check=check,
    )


def put(path: Path, key: str, mime: str) -> None:
    wrangler_r2(f'put "{BUCKET}/{key}" --file="{path.resolve()}" --content-type={mime}')


def upload(path: Path, key: str) -> None:
    """One object, or parts + index when the file is over the upload limit."""
    size = path.stat().st_size
    if size <= WRANGLER_MAX:
        put(path, key, "video/mp4")
        wrangler_r2(f'delete "{BUCKET}/{key}.parts.json"', check=False)  # a parted older version
        return
    count = -(-size // PART)
    with path.open("rb") as f:
        for i in range(count):
            part = path.with_name(f"{path.name}.part{i:03d}")
            part.write_bytes(f.read(PART))
            put(part, f"{key}.part{i:03d}", "application/octet-stream")
            part.unlink()
    index = path.with_name(f"{path.name}.parts.json")
    index.write_text(json.dumps({"size": size, "part": PART, "count": count, "type": "video/mp4"}))
    wrangler_r2(f'delete "{BUCKET}/{key}"', check=False)  # a single-object older version
    put(index, f"{key}.parts.json", "application/json")  # last: the parts are all in place


def publish_video(src: Path, name: str, crf: int, work: Path, send: bool) -> dict:
    """Full-quality MP4 with audio, uploaded to R2 as media/<name>.mp4."""
    for old in SITE_MEDIA.glob(f"{name}.*"):  # earlier static-asset versions (parts, fallback)
        old.unlink()
    out = encode(src, work / f"{name}.mp4", crf)
    key = f"{name}.mp4"
    if send:
        upload(out, key)
    print(f"{name}: {out.stat().st_size / 2**20:.1f} MiB (crf {crf})" + (" -> R2" if send else ""))
    return {"file": key, "bytes": out.stat().st_size}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("clip", type=Path, help="geomosaic .mp4 written by `sgs geomosaic`")
    p.add_argument("--stills", type=Path, help="directory written by `sgs geomosaic --stills`")
    p.add_argument("--crf", type=int, default=21)
    p.add_argument("--no-upload", action="store_true", help="encode only, skip the R2 upload")
    args = p.parse_args()

    SITE_MEDIA.mkdir(parents=True, exist_ok=True)
    stem = args.clip.with_suffix("")
    work = args.clip.parent / "publish"
    work.mkdir(exist_ok=True)
    manifest = json.loads(stem.with_name(stem.name + ".manifest.json").read_text())
    send = not args.no_upload
    videos = {}
    monitor = stem.with_name(stem.name + ".monitor.mp4")
    if monitor.exists():
        videos["monitor"] = publish_video(monitor, "monitor", args.crf, work, send)
        shutil.copyfile(stem.with_name(stem.name + ".monitor.jpg"), SITE_MEDIA / "poster.jpg")
    else:
        shutil.copyfile(args.clip.with_suffix(".poster.jpg"), SITE_MEDIA / "poster.jpg")
    videos["clean"] = publish_video(args.clip, "clean", args.crf, work, send)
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
        "motion": manifest["config"].get("motion")
        or ("fresh" if manifest["config"].get("fresh") else "sticky"),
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
