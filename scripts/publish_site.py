"""Copy a geomosaic render into site/public/media/ for the showcase Worker.

    python scripts/publish_site.py output/geo/clip.mp4 --stills output/geo/stills
    cd site && npx wrangler deploy

Videos are re-encoded for the web *without audio* (the source music is not ours to publish) and
kept under the Workers static-asset limit (25 MiB per file) by raising the CRF until they fit.
Stills are the ``*_strip.jpg`` files (source | land cover | satellite) written by
``sgs geomosaic --stills``. Nothing here is committed: site/public/media/ is git-ignored.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

LIMIT = 24 * 1024 * 1024  # under the 25 MiB per-file asset limit, with headroom
SITE_MEDIA = Path(__file__).resolve().parent.parent / "site" / "public" / "media"


def web_encode(src: Path, dst: Path, crf: int) -> Path:
    """H.264 + faststart, no audio. Raise the CRF until the file fits the asset limit."""
    while True:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-an", "-c:v", "libx264",
             "-crf", str(crf), "-preset", "slow", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(dst)],
            check=True,
        )  # fmt: skip
        size = dst.stat().st_size
        print(f"{dst.name}: crf {crf}, {size / 2**20:.1f} MiB")
        if size <= LIMIT:
            return dst
        crf += 2


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("clip", type=Path, help="geomosaic .mp4 written by `sgs geomosaic`")
    p.add_argument("--stills", type=Path, help="directory written by `sgs geomosaic --stills`")
    p.add_argument("--crf", type=int, default=22)
    args = p.parse_args()

    SITE_MEDIA.mkdir(parents=True, exist_ok=True)
    stem = args.clip.with_suffix("")
    manifest = json.loads(stem.with_name(stem.name + ".manifest.json").read_text())
    web_encode(args.clip, SITE_MEDIA / "geomosaic.mp4", args.crf)
    comparison = stem.with_name(stem.name + ".comparison.mp4")
    if comparison.exists():
        web_encode(comparison, SITE_MEDIA / "comparison.mp4", args.crf + 2)
    shutil.copyfile(args.clip.with_suffix(".poster.jpg"), SITE_MEDIA / "poster.jpg")

    s = manifest["summary"]
    t = manifest["target"]
    w, h = manifest["output"]["size"]
    fps = t["fps"]
    a, _, b = str(fps).partition("/")
    seconds = t["frame_count"] / (float(a) / float(b or 1))
    summary = {
        **s,
        "candidates": sum(v["candidates"] for v in manifest["window_sets"].values()),
        "dates": sorted({r["date"] for r in manifest["scenes"]}),
        "clip": f"{seconds:.0f} s clip · {w} × {h} · {float(a) / float(b or 1):.0f} fps · no audio",
        "engine": manifest["engine"],
        "stills": [],
    }
    if args.stills:
        for strip in sorted(args.stills.glob("*_strip.jpg")):
            m = json.loads(
                strip.with_name(strip.name.replace("_strip.jpg", ".manifest.json")).read_text()
            )
            f = m["frames"][0]
            shutil.copyfile(strip, SITE_MEDIA / strip.name)
            summary["stills"].append({"file": strip.name, "frame": f["frame"], **f["metrics"]})
        summary["stills"].sort(key=lambda r: r["frame"])
    (SITE_MEDIA / "summary.json").write_text(json.dumps(summary, indent=1))
    print(f"site media ready in {SITE_MEDIA}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
