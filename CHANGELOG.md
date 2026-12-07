# Changelog

## Unreleased

### Added
- Tile zoom and rotation variants (`build-library --zooms --rotations`). Each variant is
  resampled from the scene along its true ground footprint, with zoom, rotation and sampling
  recorded per tile (`tile-v2`, catalogue schema 2).
- Video ingestion: `fetch-video` (yt-dlp), `probe` and `extract-frames` (FFmpeg) with
  per-frame timestamps.
- `animate`: frame sequence → MP4 with source audio, side-by-side comparison video and an
  animation manifest (`sgs-animation-manifest/1`: tile table plus per-frame tile indices and
  metrics, including flicker counts). Sticky cells re-match only cells whose target changed.
- `--unique-by location` (mosaic and animate): one variant per ground location per frame.
- `gallery`: local preview page `output/index.html`, refreshed by `mosaic` and `animate`.

### Changed
- Matching is `match-v2`. The global assignment is pruned exactly (each cell's optimum is among
  its n cheapest tiles), and cost matrices are computed on threads. The optimal total cost is
  unchanged; cells that tie exactly (such as identical letterbox cells) may swap tiles. Matching a
  32×32 frame against 24,776 tiles went from 11.7 s to 7.5 s, measured with a render running
  alongside.

## 0.1.0 — 2026-12-07

### Added
- Milestone 0: project setup, docs, CI.
- Milestone 1: Sentinel-2 ingestion (Earth Search COG windows, SCL mask), SVY21 preparation,
  URA boundary, traceable tile library, `coverage` inspection.
- Milestone 2: single-frame photomosaic with global assignment, manifests, contact sheets,
  benchmarks and the proof-of-concept report.
