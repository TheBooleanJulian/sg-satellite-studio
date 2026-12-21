<div align="center">

# SG Satellite Studio

**Turns an animation into a photomosaic of real, traceable Sentinel-2 satellite imagery of Singapore. First showcase: Bad Apple!!**

<!-- tbj:badges:start · managed by tbj-brand — edits inside are overwritten -->
[![License](https://img.shields.io/badge/license-AGPLv3%20%2F%20Commercial-00E5FF)](LICENSE)
[![thebooleanjulian.dev](https://img.shields.io/badge/by-thebooleanjulian.dev-05060D)](https://thebooleanjulian.dev)
<!-- tbj:badges:end -->

</div>

---

## What it does

SG Satellite Studio rebuilds every frame of a video out of real satellite photos of Singapore.
Each cell of each frame is a patch of actual ground: forest for black, reclaimed sand and port
for white, water and suburbs in between. Every cell records where on the island it came from,
which Sentinel-2 scene and date, and under what licence. Nothing is AI-generated or synthetic.

The first showcase is *Bad Apple!! — Singapore Satellite Edition*. Any MP4, MOV, WebM or GIF
animation works.

There are two engines. The **geomosaic** (`geomosaic`, recommended) draws the silhouette with
real Singapore edges: black becomes forest, white becomes built-up land, and each block is a
1–3.6 km window of untouched imagery whose own tree line traces the animation's outline. The
**photomosaic** (`mosaic`, `animate`) matches many small tiles on brightness.

**Live showcase:** [sg-satellite-studio.thebooleanjulian.dev](https://sg-satellite-studio.thebooleanjulian.dev)

## Features

- **Real imagery pipeline:** Sentinel-2 L2A scenes from the open Earth Search catalogue. Only the
  Singapore window is downloaded. Scenes are reprojected to SVY21 (EPSG:3414) at their native
  10 m GSD, with per-pixel cloud and shadow masking.
- **Singapore-wide coverage:** the coverage boundary comes from URA's planning areas, offshore
  islands included. Tiles are linked to planning areas by spatial intersection.
- **Traceable tile library:** each tile stores its footprint, scene, acquisition date, GSD,
  quality scores, licence and checksum, in SQLite plus a feature matrix.
- **Tile zoom and rotation:** `--zooms 0.5,1,2` zooms out or in on the ground; `--rotations
  0,90,180,270` (any angle) turns the footprint. Variants are resampled from the scene along their
  true rotated or scaled footprint and recorded as such.
- **Monitor video:** each window is labelled with its planning area, beside a data and map
  panel: frame, match, original vs land cover, a map of where the frame comes from, and the
  featured window's place, coordinates, date, view width, rotation, source and cloud.
- **Geomosaic (land-cover matching):** frames are reduced to white share, mask and edges; the
  Sentinel-2 scene classification gives urban, vegetation, water and bare land; about 800,000
  candidate windows (positions × 16 rotations × 4 zoom-outs × scenes) are scored on how well
  their land cover traces the silhouette. An adaptive quadtree layout (one window for a uniform
  frame, down to 16×16 at edges), no ground overlap between windows, a seam pass for
  continuous land cover and dates, hopping windows (every cell changes every frame, but to a
  neighbour's view or a look-alike, so still scenes reshuffle instead of flashing), dark water accepted as black but not bright blue water,
  a stricter cloud rule for big windows, and output in the source aspect (4:3, no bars).
- **Looks like Singapore:** light areas are built from housing estates and urban blocks, dark
  areas from forest, parks and water, and a spread penalty draws places from across the island.
- **Photomosaic engine:** luminance and sub-cell layout matching, then an optimal global
  assignment so no tile repeats within a frame (optionally no *place* repeats either, across
  rotations and zooms). Reuse and temporal-stability terms are built in. Runs are deterministic.
- **Animated mosaics:** `animate` matches a whole frame sequence and streams it to an MP4 with the
  source audio, plus a side-by-side comparison video. Sticky cells keep their tile until their
  target changes, so still areas never flicker and only moving cells are re-matched (about
  0.4 s per 1080p frame with 24,776 tiles).
- **Video ingestion:** `fetch-video` (via yt-dlp) and `extract-frames` (FFmpeg) store exact
  timestamps for every processed frame.
- **Manifests:** JSON and CSV per output, with every cell's tile id, coordinates, planning areas,
  scene, date and licence, plus contact sheets and comparison images.
- **Inspection:** coverage statistics, a footprint GeoJSON, an atlas image, benchmarks, and a
  local preview page (`output/index.html`) of every render.

## Tech Stack

Python 3.12 · NumPy · SciPy (`linear_sum_assignment`) · Pillow · rasterio (bundled GDAL) ·
Shapely · pyproj · FFmpeg · SQLite. Optional: yt-dlp. Dev: pytest and ruff.

## Screenshots

![Target vs. mosaic](docs/poc/silhouette-32x32-comparison.jpg)
*Synthetic test target (left) and its 32×32 mosaic of 1,024 distinct Singapore tiles (right).*

![Library atlas](docs/poc/library-atlas.jpg)
*The tile library drawn at its true locations.*

*Both images contain modified Copernicus Sentinel data 2023, 2025, 2026.*

## Quick Start

```bash
uv venv --python 3.12 .venv            # or: py -3.12 -m venv .venv
uv pip install --python .venv/Scripts/python.exe -r requirements-dev.txt
PY=.venv/Scripts/python.exe            # .venv/bin/python on Linux/macOS

$PY -m sg_satellite.cli doctor                   # environment, data and network check
$PY -m sg_satellite.cli fetch-boundary           # URA planning areas (data.gov.sg)
$PY -m sg_satellite.cli ingest --max-scenes 4    # ~50 MB per scene, reprojected to SVY21
$PY -m sg_satellite.cli build-library            # 480x270 m tiles -> library "sg-s2"
$PY -m sg_satellite.cli coverage                 # stats, GeoJSON and atlas in output/
$PY -m sg_satellite.cli mosaic --input tests/fixtures/targets/silhouette_card.png --output output/card.png

# Animation frames
$PY -m sg_satellite.cli fetch-video --url "https://youtu.be/FtutLA63Cp8" --name bad-apple   # needs yt-dlp
$PY -m sg_satellite.cli extract-frames --name bad-apple                                    # 6,572 PNGs + frames.json
$PY -m sg_satellite.cli mosaic --input data/source/animations/bad-apple/frames/frame_001000.png --output output/frame1000.png

# Geomosaic (land cover): stills, then a 10 s clip; the first run builds window sets (~8 min)
$PY -m sg_satellite.cli geomosaic --name bad-apple --stills 2250,6500,3240 --output output/geo/stills
$PY -m sg_satellite.cli geomosaic --name bad-apple --start 30 --duration 10 --output output/geo/clip.mp4

# Animated photomosaic (rotation library recommended)
$PY -m sg_satellite.cli build-library --name sg-s2-r4 --rotations 0,90,180,270
$PY -m sg_satellite.cli animate --name bad-apple --library sg-s2-r4 --start 30 --duration 10 --output output/anim/clip.mp4
$PY -m sg_satellite.cli animate --name bad-apple --library sg-s2-r4 --output output/anim/full.mp4   # whole video, ~45 min
```

**Previews:** every `mosaic` or `animate` run under `output/` refreshes `output/index.html`.
Open it in a browser to play the videos and browse the stills, contact sheets and manifests.
Rebuild it with `$PY -m sg_satellite.cli gallery`.

Only fetch and process videos you have the right to use. Fetched media stays in the git-ignored
`data/` folder.

**Showcase site:** `python scripts/publish_site.py output/geo/clip.mp4 --stills output/geo/stills`
encodes the monitor and clean videos with audio and uploads them to the R2 bucket
`sg-satellite-studio-media` (needs `wrangler login`), and copies posters, stills and
`summary.json` into `site/public/media/`; then `cd site && npx wrangler deploy`. Videos over
300 MB go up as parts that the Worker joins.

**Full length in segments:** render consecutive segments in parallel, e.g.
`sgs geomosaic --name bad-apple --start 0 --duration 55 --no-monitor --no-comparison --no-audio
--output output/geo/full/seg0.mp4` (and 55, 110, 165 to the end), then join them with
`sgs geomosaic --name bad-apple --replay seg0.manifest.json,seg1.manifest.json,…
--output output/geo/full/bad-apple.mp4`, which renders the monitor, audio and one manifest
without matching again.

## Configuration

No API keys are needed; both data sources are anonymous. Optional environment variables are listed
in `.env.example`:

| Variable | Default | Purpose |
|---|---|---|
| `SGS_DATA_DIR` | `./data` | boundaries, scenes, libraries and animations |
| `SGS_STAC_URL` | Earth Search v1 | STAC API for the Sentinel-2 provider |
| `SGS_STAC_COLLECTION` | `sentinel-2-c1-l2a` | STAC collection |

Main knobs:
- `build-library`: `--tile-size`, `--zooms`, `--rotations`, `--min-valid`, `--cloud-buffer`, `--per-location`
- `mosaic`: `--grid`, `--size`, `--fit pad|crop|stretch`, `--render-mode colour|grayscale`, `--weights` (e.g. `spread=0`, `water=0`), `--duplicates`, `--unique-by tile|location`, `--candidates`, `--lum-correction`, `--mapping-percentiles 2,80`, `--spread-radius`, `--spread-same-place`
- `geomosaic`: `--layout 1a2a4a8a16|8a16|8`, `--margin`, `--motion hop|sticky|fresh` (`--carryover` = sticky) + `--sticky 0.03|off`, `--no-monitor`, `--seam-weight`, `--date-weight`, `--height`, `--scenes`, `--stills`, plus `--start`/`--duration`, `--no-audio`, `--no-comparison`, `--crf`
- `animate`: the mosaic options plus `--start`/`--duration` (seconds), `--sticky 0.08|off`, `--no-audio`, `--no-comparison`, `--crf`

## Project Structure

```
sg_satellite/            engine + CLI (python -m sg_satellite.cli)
  ingestion/             provider interface, Sentinel-2 adapter, synthetic test provider
  boundary.py geo.py     Singapore boundary, CRS transforms
  prepare.py library.py  reprojection, tiling (zoom/rotation variants), catalogue build
  features.py matching.py composition.py manifest.py
  video.py               fetch / probe / frame extraction / MP4 encoding
  animation.py           sequence matching (sticky cells) and video render
  geomosaic.py           land-cover geomosaic: windows, adaptive layout, seams, render
  monitor.py             data/map monitor video: place labels, panel, credits
  assets/fonts/          brand fonts (SIL OFL)
  gallery.py             local preview page
  coverage.py benchmark.py targets.py pipeline.py cli.py
scripts/                 evaluation helpers; publish_site.py prepares the showcase media
site/                    static showcase page + wrangler.jsonc (Cloudflare Worker, media git-ignored)
tests/                   unit, integration (synthetic fixtures), opt-in network tests
docs/                    spec, architecture, sources, licensing, plan, PoC report
data/ output/            local only, git-ignored
```

## Status & Roadmap

- [x] M0 setup · [x] M1 satellite tile library · [x] M2 single-frame mosaic
- [x] Tile zoom and rotation variants · [x] Video fetch and frame extraction
- [x] M3 animation matching: sticky cells, place uniqueness, rendered segments with flicker metrics
- [x] M4 full Bad Apple!! render with audio (local)
- [x] Geomosaic engine (land cover, adaptive layout), monitor video, and a live showcase of a 10 s clip
- [ ] M5 map of each frame's tile locations · [ ] M6 web app · [ ] M7 hardening

**Time spent (to 21 December 2026):** about 16 hours of hands-on working sessions
(7–21 December) and about 45 hours of rendering on one desktop PC (v1 about 12 h, v2 6.3 h,
v3 18.6 h, v4 8.3 h, the last re-matching only failing frames), on top of previews and stills.

Details: [docs/development-plan.md](docs/development-plan.md) and
[docs/poc-report.md](docs/poc-report.md). Further docs: [architecture](docs/architecture.md),
[imagery sources](docs/imagery-sources.md), [licensing](docs/licensing.md), [spec](docs/spec.md).

Tests: `$PY -m pytest` (offline) and `$PY -m pytest -m network` (live catalogue check).

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## Data attribution

Output built from the Sentinel-2 library must carry *"Contains modified Copernicus Sentinel data
[year(s)]"*; each manifest's `attribution` field lists the exact years. The coverage boundary
contains information from URA's Master Plan 2019 Planning Area Boundary (No Sea), accessed from
data.gov.sg under the Singapore Open Data Licence v1.0. Bad Apple!! is not included in this
repository; its rights belong to their holders ("Bad Apple!!" feat. nomico, Alstroemeria
Records, from ZUN's Touhou Project theme; shadow-art PV by Anira). Fonts: Chakra Petch, IBM
Plex Sans and JetBrains Mono, SIL Open Font License 1.1 (licences in `sg_satellite/assets/fonts/`).

<!-- tbj:license:start · managed by tbj-brand — edits inside are overwritten -->
## License

This project is dual licensed.

- **Community Edition** — [GNU Affero General Public License v3 (AGPLv3)](LICENSE). Free to use, modify, and self-host. If you distribute a modified version or run it as a network service, you must make the corresponding source available.
- **Commercial License** — for organisations that want to embed, modify, or distribute this software without AGPLv3's obligations. See [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md).
<!-- tbj:license:end -->

<!-- tbj:footer:start · managed by tbj-brand — edits inside are overwritten -->
---

<div align="center">
<sub>Built by <a href="https://github.com/TheBooleanJulian">@TheBooleanJulian</a> · <a href="https://thebooleanjulian.dev">thebooleanjulian.dev</a></sub>
</div>
<!-- tbj:footer:end -->
