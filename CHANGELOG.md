# Changelog

## Unreleased

### Added
- Tile zoom and rotation variants (`build-library --zooms --rotations`). Each variant is
  resampled from the scene along its true ground footprint, with zoom, rotation and sampling
  recorded per tile (`tile-v2`, catalogue schema 2).
- Video ingestion: `fetch-video` (yt-dlp), `probe` and `extract-frames` (FFmpeg) with
  per-frame timestamps.

## 0.1.0 — 2026-12-07

### Added
- Milestone 0: project setup, docs, CI.
- Milestone 1: Sentinel-2 ingestion (Earth Search COG windows, SCL mask), SVY21 preparation,
  URA boundary, traceable tile library, `coverage` inspection.
- Milestone 2: single-frame photomosaic with global assignment, manifests, contact sheets,
  benchmarks and the proof-of-concept report.
