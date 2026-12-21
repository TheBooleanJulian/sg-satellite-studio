# Changelog

## 0.3.0 — 2026-12-21

The v4 render (v3 with every big tile passing the block rule, made with `geomosaic-patch`) is
live: pixel agreement 0.936, white IoU 0.802, no carry-over; 8.3 h of compute instead of a
full re-render.

### Fixed (big tiles leaving gaps, 2026-12-13)
- Big tiles no longer leave a chunk of the silhouette out at their edge. The split rule of
  0.2.0 judged a big tile by its mean cost, and a white blob clipping a quarter tile's corner
  is only a few percent of the quarter (v3: 1,254 of 1,669 quarter tiles had an
  eighth-of-frame block over 20% wrong). A big tile's window must now get every grid-8-sized
  block at most 15% wrong (`block_grid`, `block_max`); otherwise the cell picks another
  window or splits. On the ten reported frames white IoU rose from 0.07–0.87 to 0.26–0.88
  (0:44: 0.24 → 0.50); quarter tiles remain where the ground fits block by block.

### Added
- `geomosaic-patch`: re-match only the frames of a finished render whose big tiles break the
  block rule, instead of a full re-render. Failing frames (with gaps of up to 3 frames) form
  runs; each run starts from the frames before it (windows, ground, hop history) and runs on
  until its last frame shares no window with the next kept frame (the run's joining frame rules
  out, cell by cell, the next kept frame's windows). Writes a manifest that
  `geomosaic --replay` renders; resumes if interrupted.
- Time spent (hands-on and rendering) in the README, `handover.md` and the site's new "Making
  of" section. The site's "How a frame is made" now describes the quadtree and hop motion.

## 0.2.0 — 2026-12-13

### Fixed (big tiles, 2026-12-12)
- Big tiles no longer show poorly matched windows. The layout kept a quarter tile whole on the
  cost of its best window, but hop then gave it one far down the list (over the full render:
  best 0.06, shown 0.22 on average; airfields, sand and pale reservoirs in black areas).
  Coarse cells now pick first, and a cell above the finest grid whose window costs more than
  `big_max_cost` (0.10, or `big_slack` 0.03 above its best) splits for that frame. 0:40–0:50:
  quarter tiles 0.07, pixel agreement 0.947, no tile over 35% wrong.
- The fallback for a cell whose candidate list is used up is vectorised (batched cost rows,
  partial sort, array overlap check): the slowest stretch went from 10 s to 2.6 s a frame.

### Changed (hop, quadtree, dark water, 2026-12-11)
- Motion `hop` is the new video default (`--motion hop|sticky|fresh`; `--carryover` =
  sticky). Every cell still changes every frame, but never back to a window it showed in its
  last 8 frames, and it prefers a window a neighbouring cell showed last frame and one whose
  mean colour is close to the window it replaces. Still scenes reshuffle similar views instead
  of flashing all-new ones (`fresh`, every window new and off the previous frame's ground,
  flickered at 30 fps). A panning `drift` mode was tried and dropped (Julian: no panning).
- Layout is a quadtree over 1, 2, 4, 8 and 16 cells per side (`--layout 1a2a4a8a16`, the
  default). A cell splits only where four smaller windows fit clearly better, so a uniform
  black or white frame is one or a few big windows instead of 64 mixed ones. Grids 1 and 2
  use magnified windows (3×/2× and 2×/1.5×/1×) because no clean 14 km window exists.
- Land cover lc-5: water as dark and green as vegetation (`dark water`) stays acceptable for
  black (cost 0.2); bright or blue water now counts as fully wrong for black (was 0.5). The
  monitor's land-cover legend shows both kinds.

### Added (full length, 2026-12-10)
- `geomosaic --replay`: join segment manifests (rendered in parallel) into one video with
  continuous audio, monitor state and window table, without matching again. Window rows carry
  `cand`, their index in the window set.
- Videos over wrangler's 300 MB limit are uploaded to R2 as 256 MiB parts plus an index; the
  Worker joins them per range request.

### Added (monitor and fresh frames, 2026-12-10)
- No carry-over (`fresh`, default for `geomosaic` videos): every frame takes new windows
  everywhere, and none on ground shown in the previous frame (the previous frame's windows block
  their ground for one frame). `--carryover` brings back sticky cells.
- Monitor video `<stem>.monitor.mp4` (1920×1080, with audio): the mosaic with each window's
  place name (URA planning area) as a faint corner label, plus a data and map panel. The panel
  shows frame and time, the original beside the land cover the windows show (vegetation,
  built-up, water, bare ground, with a legend), match, a Singapore map of this
  frame's windows and all places so far, and a featured window (place, coordinates, capture
  date, view width, rotation, zoom, satellite, scene cloud, local map). It also shows the
  frame's dates, view sizes, built-up vs white shares, carry-over count and credits.
  The featured window is a big one the silhouette's outline crosses, with mixed land cover and
  little water, and not a planning area featured in the last 15 frames, so it is no longer
  almost always a water-catchment forest block. It is marked on the panel map only, not on
  the mosaic.
- Manifest window rows carry `place`; frames carry `carried_over`.
- Brand fonts vendored under `sg_satellite/assets/fonts/` (SIL OFL 1.1).
- Showcase: the monitor and clean videos at full quality with audio, stored in the R2 bucket
  `sg-satellite-studio-media` and served by the Worker with byte ranges to a plain `<video>`.
  `publish_site.py` uploads them with `wrangler r2 object put`. Full credits are on the page.

### Added (geo-v1, 2026-12-09)
- `geomosaic`: a land-cover engine that draws the animation with real Singapore edges. Black
  becomes vegetation and white becomes built-up land, using whole windows of untouched Sentinel-2
  imagery whose own land-cover boundary follows the silhouette (no tone change, no overlay).
  - Frame extraction step: white-share map, mask, edge map and dominant colours per frame.
  - Land cover from the Sentinel-2 SCL (urban, vegetation, water, bare sand).
  - Candidate windows over every clean position, 16 rotations and 4 zoom-outs of every scene,
    cached under `data/processed/geomosaic/`.
  - Adaptive layout: an 8×8 grid whose blocks split into 16×16 cells only where that fits the
    edge clearly better, with hysteresis over time.
  - Windows never overlap on the ground; a seam pass prefers neighbours' dates and continuing
    land cover; sticky cells keep a window until its part of the frame changes.
  - Big windows use a stricter cloud rule, including a detector for small puffs the SCL misses.
  - Output keeps the source aspect (1440×1080 for Bad Apple!!): no letterbox bars.
  - Manifest `sgs-geomosaic-manifest/1`: a window table (scene, date, centre, rotation, scale,
    ground size) and per frame the layout boxes with window indices and metrics.
- `site/`: static showcase page (Unified UI) for a Cloudflare Worker, filled by
  `scripts/publish_site.py`.

### Changed (match-v3, 2026-12-09)
- Light target areas now take built-up ground (housing estates, roofs, industrial blocks)
  instead of reclaimed sand: target white maps to the library's 80th luma percentile (was 98th),
  the contrast/texture/edge/histogram weights default to 0, and a water term keeps turbid water
  out of light cells. `--mapping-percentiles 2,98` restores the old look.
- Spread penalty on by default (`spread=0.002`, radius 1.5 km, same place counts 10×): places
  are drawn from across Singapore instead of clustering. On a 10 s clip, neighbours within
  1.5 km fell from about 41 to 11 per tile and same-place repeats roughly halved, for a layout r
  of 0.950 (was 0.960).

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
