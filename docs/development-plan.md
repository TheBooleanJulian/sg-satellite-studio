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

## Milestone 3: matching optimisation — done 2026-12-08
- [x] Global assignment, no duplicate tiles within a frame (since M2); now pruned exactly
- [x] `--unique-by location`: no repeated *place* within a frame across rotations/zooms/dates
- [x] Optional temporal matching: sticky cells (default) and the `temporal` weight (`--sticky off`)
- [x] Flicker metrics per frame (tile changes, target-changed cells, unwarranted changes)
- [x] Rendered segments from the real video with visual comparisons (PoC report section 6)
- [x] Speed: about 0.4 s per 1080p frame with the 24,776-tile rotation library
- [x] Soft geographic diversity penalty (`spread`, 2026-12-09): neighbours within 1.5 km and
      same-place repeats cost extra; on by default (PoC report section 7)
- [x] Weight tuning (2026-12-09, `match-v3`): urban look for light areas, water term, spread
- [ ] Adaptive layout (big tiles in flat regions, small at edges): prototype stills only,
      awaiting Julian's choice of layout

## Milestone 4: full video processing — done locally 2026-12-08
- [x] Probing, frame extraction, timestamps, letterbox handling (`--fit pad`)
- [x] Full Bad Apple!! render, MP4 encode, source audio, comparison video, animation manifest
- [ ] Resume an interrupted render (a full run is ~45 min, so restarting is acceptable for now)
- Renders stay local (third-party animation); `output/index.html` is the preview page.

## Added 2026-12-09: geomosaic and showcase
- [x] Land-cover geomosaic engine (`geomosaic`, `geo-v1`): frame extraction, SCL land cover,
      candidate windows, adaptive 8→16 layout, ground non-overlap, seam pass, sticky cells,
      stricter cloud rule for big windows, source-aspect output
- [x] 10 s clip rendered and live without audio at sg-satellite-studio.thebooleanjulian.dev
- [ ] Full-length geomosaic render; decide whether to publish it
- [ ] Puff detection for small urban windows

## Milestones 5–7
Geographic intelligence (map endpoint), web app, hardening. Not started.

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
   (AGPLv3 + commercial, thebooleanjulian-brand tool tier).
