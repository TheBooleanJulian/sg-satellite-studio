"""Command-line interface: ``python -m sg_satellite.cli <command> --help``."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import boundary, config, matching
from .composition import parse_pair

log = logging.getLogger("sg_satellite")


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _weights(text: str | None) -> matching.MatchWeights:
    if not text:
        return matching.MatchWeights()
    kw = {}
    for part in text.split(","):
        k, v = part.split("=")
        kw[k.strip()] = float(v)
    return matching.MatchWeights(**kw)


def _refresh_gallery(output: Path) -> None:
    """Rebuild output/index.html when a render lands under ./output."""
    from .gallery import write_gallery

    root = Path("output").resolve()
    if root in output.resolve().parents:
        log.info("previews: %s", write_gallery(root))


def _place_options(args) -> dict:
    lo, hi = (float(x) for x in args.mapping_percentiles.split(","))
    return {
        "mapping_percentiles": (lo, hi),
        "spread_radius_m": args.spread_radius,
        "spread_same_place": args.spread_same_place,
    }


def _add_place_args(s) -> None:
    s.add_argument(
        "--mapping-percentiles",
        default="2,80",
        help="library luma percentiles that target black,white map to (2,98 = brightest sand)",
    )
    s.add_argument("--spread-radius", type=float, default=1500.0, help="metres")
    s.add_argument(
        "--spread-same-place", type=float, default=10.0, help="same-place repeats count this much"
    )


# -- commands ----------------------------------------------------------------------------
def cmd_doctor(args) -> int:
    ok = True
    report = {"python": sys.version.split()[0], "packages": {}, "tools": {}, "data": {}}
    if sys.version_info[:2] != (3, 12):
        report["python_note"] = "the project targets Python 3.12"
    for pkg in ("numpy", "scipy", "pillow", "rasterio", "shapely", "pyproj"):
        try:
            report["packages"][pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            report["packages"][pkg] = "MISSING"
            ok = False
    import rasterio

    report["packages"]["gdal (bundled)"] = rasterio.__gdal_version__
    for tool in ("ffmpeg", "ffprobe"):
        report["tools"][tool] = "found" if shutil.which(tool) else "MISSING (needed for video)"
    d = config.data_dir()
    d.mkdir(parents=True, exist_ok=True)
    report["data"]["data_dir_writable"] = os.access(d, os.W_OK)
    bp = boundary.default_path()
    report["data"]["boundary"] = boundary.load_provenance(bp) if bp.exists() else "not fetched"
    from .pipeline import prepared_scene_dirs

    report["data"]["prepared_scenes"] = [p.name for p in prepared_scene_dirs()]
    libs = config.libraries_dir()
    report["data"]["libraries"] = sorted(p.name for p in libs.iterdir()) if libs.exists() else []
    if not args.offline:
        from .net import request_json

        for name, url in (
            ("stac", f"{config.STAC_URL}/collections/{config.STAC_COLLECTION}"),
            ("data.gov.sg", boundary.POLL_URL),
        ):
            try:
                request_json(url, timeout=20, retries=1)
                report.setdefault("network", {})[name] = "reachable"
            except Exception as exc:
                report.setdefault("network", {})[name] = f"UNREACHABLE: {exc}"
    report["status"] = "ok" if ok else "missing dependencies"
    _print(report)
    return 0 if ok else 1


def cmd_fetch_boundary(args) -> int:
    path = boundary.fetch_boundary()
    _print(boundary.load_provenance(path))
    return 0


def cmd_search(args) -> int:
    from .ingestion import get_provider

    areas = boundary.load_planning_areas()
    prov = get_provider(args.provider)
    scenes = prov.search_scenes(
        boundary.coverage_geometry(areas), (args.start, args.end), args.max_cloud, args.limit
    )
    for s in scenes:
        print(f"{s.scene_id}  {s.acquired[:10]}  scene_cloud={s.scene_cloud_cover:.1f}%")
    return 0


def cmd_ingest(args) -> int:
    from .pipeline import ingest

    res = ingest(
        args.provider,
        scene_ids=args.scene,
        date_range=(args.start, args.end),
        max_cloud=args.max_cloud,
        max_scenes=args.max_scenes,
    )
    _print(res)
    return 1 if any(r["status"] == "failed" for r in res) else 0


def cmd_build_library(args) -> int:
    from .library import TilingConfig, build_library
    from .pipeline import prepared_scene_dirs

    dirs = prepared_scene_dirs()
    if args.scenes:
        dirs = [d for d in dirs if d.name in set(args.scenes)]
    tw, th = (float(v) for v in args.tile_size.lower().split("x"))
    sw, sh = (float(v) for v in args.stride.lower().split("x")) if args.stride else (None, None)
    cfg = TilingConfig(
        tile_w_m=tw,
        tile_h_m=th,
        stride_w_m=sw,
        stride_h_m=sh,
        min_valid=args.min_valid,
        min_coverage=args.min_coverage,
        cloud_buffer_m=args.cloud_buffer,
        coverage_buffer_m=args.coverage_buffer,
        per_location=args.per_location,
        zooms=tuple(float(v) for v in args.zooms.split(",")),
        rotations=tuple(float(v) for v in args.rotations.split(",")),
    )
    info = build_library(args.name, dirs, cfg)
    _print(
        {
            k: info[k]
            for k in ("name", "accepted_tiles", "rejected_tiles", "reject_reasons", "scenes")
        }
    )
    return 0


def cmd_coverage(args) -> int:
    from .coverage import atlas, footprints_geojson
    from .library import Library
    from .pipeline import library_stats

    lib = Library.load(args.library)
    stats = library_stats(lib)
    out = Path(args.output_dir)
    stats["footprints_geojson"] = str(
        footprints_geojson(lib, out / f"{lib.info['name']}.footprints.geojson")
    )
    stats["atlas_png"] = str(atlas(lib, out / f"{lib.info['name']}.atlas.png"))
    (out / f"{lib.info['name']}.coverage.json").write_text(json.dumps(stats, indent=2))
    _print(stats)
    return 0


def cmd_mosaic(args) -> int:
    from .library import Library
    from .pipeline import mosaic_image

    lib = Library.load(args.library)
    cfg = matching.MatchConfig(
        weights=_weights(args.weights),
        candidates_per_cell=args.candidates,
        duplicates=args.duplicates,
        unique_by=args.unique_by,
        **_place_options(args),
        luminance_mapping=args.luminance_mapping,
    )
    m = mosaic_image(
        lib,
        Path(args.input),
        Path(args.output),
        grid_cr=parse_pair(args.grid),
        size=parse_pair(args.size),
        fit=args.fit,
        cfg=cfg,
        lum_correction=args.lum_correction,
        render_mode=args.render_mode,
    )
    _refresh_gallery(Path(args.output))
    fr = m["frames"][0]
    _print(
        {
            "output": args.output,
            "assignment_sha256": fr["assignment_sha256"],
            "metrics": fr["metrics"],
            "unique_tiles": len({c["tile_id"] for c in fr["cells"]}),
            "timings_s": m["timings_s"],
        }
    )
    return 0


def cmd_export_manifest(args) -> int:
    from .manifest import write_csv

    m = json.loads(Path(args.manifest).read_text())
    write_csv(m, Path(args.output))
    print(args.output)
    return 0


def cmd_fetch_video(args) -> int:
    from .video import fetch_video

    _print(fetch_video(args.url, args.name, max_height=args.max_height))
    return 0


def cmd_probe(args) -> int:
    from .video import probe

    _print(probe(Path(args.input)))
    return 0


def _video_input(args) -> Path:
    from .video import animations_dir

    if args.input:
        return Path(args.input)
    return animations_dir() / args.name / "source.mp4"


def cmd_extract_frames(args) -> int:
    from .video import animations_dir, extract_frames

    src = _video_input(args)
    out = Path(args.output_dir) if args.output_dir else animations_dir() / args.name / "frames"
    rec = extract_frames(
        src, out, fps=args.fps, start=args.start, duration=args.duration, width=args.width
    )
    _print({k: v for k, v in rec.items() if k != "frames"} | {"output_dir": str(out)})
    return 0


def cmd_animate(args) -> int:
    from .animation import eval_fraction, render_animation
    from .library import Library
    from .video import animations_dir

    frames_dir = (
        Path(args.frames_dir) if args.frames_dir else animations_dir() / args.name / "frames"
    )
    record = json.loads((frames_dir / "frames.json").read_text())
    fps = eval_fraction(record["output_fps"])
    first_ts = record["frames"][0]["timestamp_ms"] / 1000 if record["frames"] else 0.0
    start = max(0, round((args.start - first_ts) * fps))
    count = round(args.duration * fps) if args.duration else None
    audio = None
    if not args.no_audio:
        audio = Path(args.audio) if args.audio else frames_dir.parent / record["source_file"]
        if not audio.exists():
            log.warning("no audio: %s not found", audio)
            audio = None
    cfg = matching.MatchConfig(
        weights=_weights(args.weights),
        candidates_per_cell=args.candidates,
        duplicates=args.duplicates,
        unique_by=args.unique_by,
        **_place_options(args),
    )
    m = render_animation(
        Library.load(args.library),
        frames_dir,
        Path(args.output),
        start=start,
        count=count,
        grid_cr=parse_pair(args.grid),
        size=parse_pair(args.size),
        fit=args.fit,
        cfg=cfg,
        sticky=None if args.sticky == "off" else float(args.sticky),
        render_mode=args.render_mode,
        audio=audio,
        comparison=not args.no_comparison,
        crf=args.crf,
    )
    _refresh_gallery(Path(args.output))
    _print({"output": args.output, "summary": m["summary"]})
    return 0


def cmd_geomosaic(args) -> int:
    from .animation import eval_fraction
    from .geomosaic import GeoConfig, render_geomosaic, render_stills
    from .video import animations_dir

    frames_dir = (
        Path(args.frames_dir) if args.frames_dir else animations_dir() / args.name / "frames"
    )
    scenes = (
        args.scenes.split(",")
        if args.scenes
        else sorted(p.name for p in config.scenes_dir().iterdir() if (p / "image.tif").exists())
    )
    levels = sorted(int(x) for x in args.layout.split("a"))
    big, small = (levels[-2], levels[-1]) if len(levels) > 1 else (levels[0], None)
    motion = "sticky" if args.carryover else args.motion
    cfg = GeoConfig(
        height=args.height,
        big=big,
        small=small,
        coarse=tuple(levels[:-2]),
        margin=args.margin,
        sticky=None if args.sticky == "off" else float(args.sticky),
        seam_weight=args.seam_weight,
        date_weight=args.date_weight,
        motion=motion,
    )
    if args.stills:
        frames = [int(x) for x in args.stills.split(",")]
        res = render_stills(scenes, frames_dir, frames, Path(args.output), cfg, args.layout)
        _refresh_gallery(Path(args.output) / "x")
        _print(res)
        return 0
    record = json.loads((frames_dir / "frames.json").read_text())
    fps = eval_fraction(record["output_fps"])
    first_ts = record["frames"][0]["timestamp_ms"] / 1000 if record["frames"] else 0.0
    start = max(0, round((args.start - first_ts) * fps))
    count = round(args.duration * fps) if args.duration else None
    audio = None
    if not args.no_audio:
        audio = Path(args.audio) if args.audio else frames_dir.parent / record["source_file"]
        if not audio.exists():
            log.warning("no audio: %s not found", audio)
            audio = None
    m = render_geomosaic(
        scenes,
        frames_dir,
        Path(args.output),
        cfg,
        start=start,
        count=count,
        audio=audio,
        comparison=not args.no_comparison,
        monitor=not args.no_monitor,
        crf=args.crf,
        replay=[Path(x) for x in args.replay.split(",")] if args.replay else None,
    )
    _refresh_gallery(Path(args.output))
    _print({"output": args.output, "summary": m["summary"]})
    return 0


def cmd_geomosaic_patch(args) -> int:
    from .geomosaic import patch_geomosaic
    from .video import animations_dir

    frames_dir = (
        Path(args.frames_dir) if args.frames_dir else animations_dir() / args.name / "frames"
    )
    scenes = (
        args.scenes.split(",")
        if args.scenes
        else sorted(p.name for p in config.scenes_dir().iterdir() if (p / "image.tif").exists())
    )
    stats = patch_geomosaic(scenes, frames_dir, Path(args.manifest), Path(args.output))
    _print(stats)
    return 0


def cmd_gallery(args) -> int:
    from .gallery import write_gallery

    print(write_gallery(Path(args.dir).resolve()))
    return 0


def cmd_benchmark(args) -> int:
    from .benchmark import run_benchmark

    report = run_benchmark(args.library, Path(args.output), grid_cr=parse_pair(args.grid))
    _print(report)
    return 0


# -- parser ------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sg_satellite", description=__doc__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("doctor", help="check environment, data and network")
    s.add_argument("--offline", action="store_true")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("fetch-boundary", help="download the Singapore planning-area boundary")
    s.set_defaults(func=cmd_fetch_boundary)

    for name, func, hlp in (
        ("search", cmd_search, "list candidate scenes"),
        ("ingest", cmd_ingest, "download and prepare scenes"),
    ):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("--provider", default="sentinel-2")
        s.add_argument("--start", default="2023-01-01")
        s.add_argument("--end", default="2026-12-31")
        s.add_argument("--max-cloud", type=float, default=20.0, help="scene-level cloud %% filter")
        if name == "search":
            s.add_argument("--limit", type=int, default=50)
        else:
            s.add_argument("--scene", action="append", help="explicit scene id (repeatable)")
            s.add_argument("--max-scenes", type=int, default=4)
        s.set_defaults(func=func)

    s = sub.add_parser("build-library", help="cut prepared scenes into a tile library")
    s.add_argument("--name", default="sg-s2")
    s.add_argument("--scenes", nargs="*", help="prepared scene ids (default: all real scenes)")
    s.add_argument("--tile-size", default="480x270", help="footprint in metres, WxH")
    s.add_argument("--stride", help="grid stride in metres, WxH (default = tile size)")
    s.add_argument("--min-valid", type=float, default=0.95)
    s.add_argument("--min-coverage", type=float, default=0.25)
    s.add_argument("--cloud-buffer", type=float, default=300.0, help="metres")
    s.add_argument("--coverage-buffer", type=float, default=0.0, help="metres")
    s.add_argument("--per-location", choices=["best", "all"], default="best")
    s.add_argument(
        "--zooms",
        default="1",
        help="comma list; >1 zooms in (smaller footprint), <1 zooms out, e.g. 0.5,1,2",
    )
    s.add_argument(
        "--rotations",
        default="0",
        help="comma list of footprint rotations in degrees, e.g. 0,90,180,270",
    )
    s.set_defaults(func=cmd_build_library)

    s = sub.add_parser("coverage", help="inspect library coverage (stats, GeoJSON, atlas)")
    s.add_argument("--library", default="sg-s2")
    s.add_argument("--output-dir", default="output")
    s.set_defaults(func=cmd_coverage)

    s = sub.add_parser("mosaic", help="single-frame photomosaic")
    s.add_argument("--library", default="sg-s2")
    s.add_argument("--input", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--grid", default="32x32", help="COLSxROWS")
    s.add_argument("--size", default="1920x1080", help="output WxH px")
    s.add_argument("--fit", choices=["pad", "crop", "stretch"], default="pad")
    s.add_argument("--duplicates", choices=["forbid", "allow"], default="forbid")
    s.add_argument(
        "--unique-by",
        choices=["tile", "location"],
        default="tile",
        help="location: one variant (rotation/zoom/date) per place per frame",
    )
    s.add_argument(
        "--candidates", type=int, default=None, help="top-K pool per cell (default: whole library)"
    )
    s.add_argument("--luminance-mapping", choices=["library", "none"], default="library")
    s.add_argument("--lum-correction", type=float, default=0.0, help="0..1, conservative")
    s.add_argument("--render-mode", choices=["colour", "grayscale"], default="colour")
    s.add_argument("--weights", help="e.g. luminance=1,layout=0.75,spread=0.002,water=0.3")
    _add_place_args(s)
    s.set_defaults(func=cmd_mosaic)

    s = sub.add_parser("export-manifest", help="convert a manifest JSON to CSV")
    s.add_argument("--manifest", required=True)
    s.add_argument("--output", required=True)
    s.set_defaults(func=cmd_export_manifest)

    s = sub.add_parser("fetch-video", help="download a video URL with yt-dlp (optional tool)")
    s.add_argument("--url", required=True)
    s.add_argument("--name", required=True, help="animation name, e.g. bad-apple")
    s.add_argument("--max-height", type=int, default=720)
    s.set_defaults(func=cmd_fetch_video)

    s = sub.add_parser("probe", help="ffprobe summary of a video")
    s.add_argument("--input", required=True)
    s.set_defaults(func=cmd_probe)

    s = sub.add_parser("extract-frames", help="decode frames with ffmpeg + timestamps")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--input", help="local video file")
    g.add_argument("--name", help="animation fetched with fetch-video")
    s.add_argument("--output-dir", help="default: data/source/animations/<name>/frames")
    s.add_argument("--fps", type=float, help="output frame rate (default: source rate)")
    s.add_argument("--start", type=float, default=0.0, help="seconds")
    s.add_argument("--duration", type=float, help="seconds (default: to the end)")
    s.add_argument("--width", type=int, help="scale to this width, keeping aspect")
    s.set_defaults(func=cmd_extract_frames)

    s = sub.add_parser("animate", help="render an extracted frame sequence to a mosaic video")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--name", help="animation fetched with fetch-video, e.g. bad-apple")
    g.add_argument("--frames-dir", help="directory written by extract-frames")
    s.add_argument("--library", default="sg-s2")
    s.add_argument("--output", required=True, help="output .mp4")
    s.add_argument("--start", type=float, default=0.0, help="seconds into the source")
    s.add_argument("--duration", type=float, help="seconds (default: to the end)")
    s.add_argument("--grid", default="32x32", help="COLSxROWS")
    s.add_argument("--size", default="1920x1080", help="output WxH px")
    s.add_argument("--fit", choices=["pad", "crop", "stretch"], default="pad")
    s.add_argument("--duplicates", choices=["forbid", "allow"], default="forbid")
    s.add_argument("--unique-by", choices=["tile", "location"], default="tile")
    s.add_argument("--candidates", type=int, default=None)
    s.add_argument(
        "--sticky",
        default="0.08",
        help="re-match a cell only when its target changed by more than this (0..1), or 'off'",
    )
    s.add_argument("--render-mode", choices=["colour", "grayscale"], default="colour")
    s.add_argument("--weights", help="e.g. spread=0.002,water=0.3,temporal=0.02")
    _add_place_args(s)
    s.add_argument("--audio", help="audio source (default: the extracted video, if present)")
    s.add_argument("--no-audio", action="store_true")
    s.add_argument("--no-comparison", action="store_true", help="skip the side-by-side video")
    s.add_argument("--crf", type=int, default=18, help="x264 quality (lower = better, larger)")
    s.set_defaults(func=cmd_animate)

    s = sub.add_parser(
        "geomosaic", help="land-cover geomosaic: trees for black, built-up land for white"
    )
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--name", help="animation fetched with fetch-video, e.g. bad-apple")
    g.add_argument("--frames-dir", help="directory written by extract-frames")
    s.add_argument("--output", required=True, help="output .mp4, or a directory with --stills")
    s.add_argument("--stills", help="comma-separated frame numbers: render stills instead")
    s.add_argument("--scenes", help="comma-separated prepared scene ids (default: all)")
    s.add_argument("--start", type=float, default=0.0, help="seconds into the source")
    s.add_argument("--duration", type=float, help="seconds (default: to the end)")
    s.add_argument("--height", type=int, default=1080, help="output height; width keeps aspect")
    s.add_argument(
        "--layout",
        default="1a2a4a8a16",
        help="grids of the adaptive quadtree, coarse to fine: '1a2a4a8a16' (default), '8a16', '8'",
    )
    s.add_argument("--margin", type=float, default=0.04, help="cost gain needed to split")
    s.add_argument(
        "--carryover",
        action="store_true",
        help="same as --motion sticky",
    )
    s.add_argument(
        "--motion",
        choices=("hop", "sticky", "fresh"),
        default="hop",
        help="hop (default): every cell changes every frame, preferring its neighbours' last "
        "windows and look-alikes; sticky: windows stay until the target moves; fresh: all-new "
        "windows every frame, none on the previous frame's ground",
    )
    s.add_argument(
        "--sticky", default="0.03", help="with --carryover: re-match threshold, or 'off'"
    )
    s.add_argument("--no-monitor", action="store_true", help="skip the data/map monitor video")
    s.add_argument(
        "--replay",
        help="comma-separated manifests of consecutive segments: join them without re-matching",
    )
    s.add_argument("--seam-weight", type=float, default=0.1)
    s.add_argument("--date-weight", type=float, default=0.02)
    s.add_argument("--audio", help="audio source (default: the extracted video, if present)")
    s.add_argument("--no-audio", action="store_true")
    s.add_argument("--no-comparison", action="store_true", help="skip the side-by-side video")
    s.add_argument("--crf", type=int, default=18, help="x264 quality (lower = better, larger)")
    s.set_defaults(func=cmd_geomosaic)

    s = sub.add_parser(
        "geomosaic-patch",
        help="re-match only the frames of a geomosaic manifest whose big tiles leave gaps; "
        "writes a manifest to render with geomosaic --replay",
    )
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--name", help="animation fetched with fetch-video, e.g. bad-apple")
    g.add_argument("--frames-dir", help="directory written by extract-frames")
    s.add_argument("--manifest", required=True, help="manifest of the render to patch")
    s.add_argument("--output", required=True, help="replay manifest to write (resumes if present)")
    s.add_argument("--scenes", help="comma-separated prepared scene ids (default: all)")
    s.set_defaults(func=cmd_geomosaic_patch)

    s = sub.add_parser("gallery", help="write <dir>/index.html listing every render (previews)")
    s.add_argument("--dir", default="output")
    s.set_defaults(func=cmd_gallery)

    s = sub.add_parser("benchmark", help="measure feature/matching/composition performance")
    s.add_argument("--library", default="sg-s2")
    s.add_argument("--grid", default="32x32")
    s.add_argument("--output", default="output/benchmark.json")
    s.set_defaults(func=cmd_benchmark)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("rasterio").setLevel(logging.WARNING)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError, subprocess.CalledProcessError) as exc:
        log.error("%s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
