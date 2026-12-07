# Development plan and milestone checklist

Milestones follow spec section 20.

## Milestone 0: reconnaissance and setup — done 2026-12-07
- [x] Inspected workspace, GitHub and registry. No existing satellite project. The related
      `accurova-mosaic` (Rust/Tauri still-photo mosaic) was used for ideas only.
- [x] Python 3.12 venv, pinned `requirements.txt` / `requirements-dev.txt` (the fleet convention)
- [x] pytest, ruff (lint and format), `.gitignore`, `.env.example`, docs
- [ ] Docker Compose for PostGIS/Redis: deferred. Docker is not installed, and the hosted storage
      choice is still open (see below).

## Milestone 1: satellite data foundation — done 2026-12-07
- [x] Provider interface plus Sentinel-2 adapter (Earth Search, COG windows, SCL mask)
- [x] URA planning-area boundary (maintained dataset, licence recorded)
- [x] Reprojection to SVY21 at native GSD, coverage clipping, cloud buffer
- [x] Georeferenced tiles, features, SQLite catalogue, provenance on every tile
- [x] `coverage` CLI: stats, footprint GeoJSON, atlas
- Result: 6,188 real tiles covering 98% of the 6,315 footprints across all 55 planning areas.

## Milestone 2: single-frame photomosaic — done 2026-12-07
- [x] Grid, target cell features, baseline luminance and layout matching, global assignment
- [x] Composition, contact sheet, comparison image, manifest JSON/CSV, reproducibility hashes
- [x] Benchmarks and visual assessment ([poc-report.md](poc-report.md))

## Added 2026-12-07 (after M2)
- [x] Tile zoom and rotation variants (`--zooms`, `--rotations`), recorded per tile
- [x] Video ingestion: `fetch-video` (yt-dlp), `probe`, `extract-frames` (FFmpeg + timestamps).
      Bad Apple!! fetched locally: 480×360, 30 fps, 6,572 frames.

## Milestone 3: matching optimisation — next
- [ ] Short animation segment from a real video (ffmpeg extract → match → compose → encode)
- [ ] Tune reuse and temporal weights against measured flicker. The temporal and reuse terms
      already exist and are unit-tested.
- [ ] Geographic diversity penalty
- [ ] Speed: about 1.8 s/frame matching at 32×32 against 6,188 tiles, so the full Bad Apple
      (~6,500 frames) needs about 3 h. Options: float32 costs, parallel cost matrix, reusing the
      previous frame's assignment when the target is unchanged.

## Milestones 4–7
Full video processing, geographic intelligence (map endpoint), web app, hardening. Not started.

## Open decisions (need Julian)
1. **Hosted storage and queue.** The spec says Postgres/PostGIS + Redis/RQ + R2. The workspace
   standard is Supabase (PostGIS is available there) and no Redis. The proposal: keep SQLite and
   local files for the CLI, then move the catalogue to a Supabase schema plus R2 when the API and
   worker arrive (Milestone 6).
2. **Frontend stack and hosting.** The spec says Next.js; the workspace target is Cloudflare
   Workers. Decide at Milestone 6.
3. **Spec grid default.** 12×7 cells of 160×90 px make 1920×630, not 1920×1080. 16:9 cells only fill
   a 16:9 frame when columns equal rows. Measured default: 32×32 grid, 480×270 m tiles.
4. **Type checking.** None yet; formatter, linter and type checker are an open fleet-wide decision.
5. **GitHub repository:** created as public `TheBooleanJulian/sg-satellite-studio` on 2026-12-07
   (AGPLv3 + commercial, tbj-brand tool tier).
