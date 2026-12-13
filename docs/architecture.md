# Architecture

## Shape today (Milestones 0–4)

The project is a Python engine package, `sg_satellite`, with a CLI front end. The spec's `engine/` maps to this
package; `apps/web`, `services/api` and `services/worker` do not exist yet (Milestones 4–6).

```
ingest:   provider (STAC + COG window) -> data/source/<provider>/<scene>/ {image,scl,quality}.tif + provenance.json
prepare:  reproject to SVY21 @ native GSD  -> data/processed/scenes/<scene>/ {image,quality}.tif
library:  global SVY21 tile grid -> quality stats -> best acquisition per footprint
          -> tiles/*.png (native px), previews/*.webp, features.npz, catalog.sqlite, library.json
mosaic:   target -> fit (pad/crop/stretch) -> grid cells -> luma patches -> luminance mapping
          -> cost matrix -> global assignment (LSA) -> composition -> manifest JSON/CSV
animate:  frames.json -> per frame: target -> sticky-cell check -> re-match changed cells only
          -> incremental composition -> raw RGB piped to FFmpeg (x264 + source audio)
          -> animation manifest + side-by-side comparison video -> output/index.html
geomosaic: frame -> white share / mask / edges (source aspect) -> adaptive 8x8 / 16x16 layout
          -> land-cover cost vs cached candidate windows -> greedy, non-overlapping on the ground
          -> seam pass -> sticky cells -> untouched imagery resampled per window -> MP4 + manifest
```

| Module | Responsibility |
|---|---|
| `ingestion/base.py` | `ImageryProvider` interface, generic `Quality` classes, provenance validation |
| `ingestion/sentinel2.py` | Earth Search STAC search, COG window reads, SCL → quality mapping, provenance |
| `ingestion/fixture.py` | Synthetic test provider (labelled NOT satellite imagery) |
| `boundary.py` | URA planning-area boundary download, coverage union, planning-area spatial index |
| `geo.py` | CRS constants (EPSG:4326, EPSG:3414) and transforms |
| `prepare.py` | Reprojection to SVY21 and quality-mask alignment |
| `library.py` | Tiling, quality filtering, per-location selection, feature extraction, `Library` loader |
| `features.py` | Luma features shared by tiles and target cells (`lum-v1`) |
| `matching.py` | Cost model, candidate retrieval, global assignment, reuse/temporal terms (`match-v1`) |
| `composition.py` | Target framing, grid geometry, compositing, contact sheets |
| `manifest.py` | Manifest JSON/CSV |
| `video.py` | yt-dlp fetch (optional tool), ffprobe, FFmpeg frame extraction with timestamps, MP4 encoding, comparison video |
| `animation.py` | `SequenceMatcher` (sticky cells, uniqueness across kept and re-matched cells, flicker metrics), incremental compositor, `render_animation` |
| `monitor.py` | Data and map monitor: place names, tile labels, panel (match, map, featured window, credits) |
| `geomosaic.py` | Land-cover geomosaic (`geo-v1`): frame extraction, SCL land cover, cloud puffs, candidate window sets, adaptive layout, assignment, seams, sticky cells, render, manifest |
| `gallery.py` | Local preview page listing renders |
| `coverage.py`, `benchmark.py`, `targets.py`, `pipeline.py`, `cli.py` | Inspection, measurement, synthetic targets, orchestration, CLI |

Provider-specific code stays in `ingestion/<provider>.py`. Everything after `prepare` is
provider-agnostic.

## Key decisions

1. **Local projected CRS: SVY21 / Singapore TM (EPSG:3414).** This is the Singapore Land Authority's
   projected system, the one OneMap uses. Prepared scenes are resampled once (bilinear for RGB,
   nearest for the mask) from UTM 48N onto a 10 m SVY21 grid. The GSD never changes; source CRS and
   transform are kept in provenance.
2. **Global tile grid.** Tiles sit at multiples of the stride from the SVY21 origin, so the same
   footprint lines up across scenes. For each footprint the cleanest acquisition is kept (most valid
   pixels, then least cloud, then newest date, then scene id). Different dates are never blended
   inside one tile.
3. **Footprints are in metres; display size is separate.** The default footprint is 480×270 m
   (48×27 px at 10 m). At 32×32 on a 1920×1080 frame, cells are 60×34 px, so tiles are upscaled
   about 1.25× for display only. GSD stays 10 m in every record.
4. **Zoom and rotation variants (`tile-v2`).** `--zooms` and `--rotations` add variants of each
   footprint. A zoom of z covers (480/z × 270/z) m; rotation turns the footprint counter-clockwise on
   the ground. Every variant is sampled from the SVY21 scene along its true footprint: bilinear for
   RGB, nearest for masks, with quality and coverage measured on the same samples. Output size is
   always the native pixel count of the footprint at 10 m, so zoomed-in tiles are never upscaled in
   storage. The base variant (zoom 1, 0°) remains an exact pixel window and keeps its tile id. Each
   (variant, footprint) independently gets its cleanest acquisition. The catalogue stores `zoom`,
   `rotation_deg`, the rotated footprint polygon and `metadata.sampling`.
5. **Cloud handling.** The Sentinel-2 SCL is a per-pixel mask at 20 m native resolution. It misses
   many cloud shadows, so pixels within 300 m of any cloud, shadow or invalid pixel also count as
   invalid. A tile needs at least 95% valid pixels. Rejected tiles are still recorded with a reason.
6. **Luminance mapping.** Satellite tiles span about 0.14–0.79 luma (2nd–98th percentile). Target luma
   0..1 is mapped linearly onto a percentile range of the library before matching. Since
   `match-v3` the default is the 2nd–80th percentile, so black reads as the darkest real ground
   and white as bright built-up ground rather than the very brightest sand (decision 10). Pixel
   brightness correction is a separate setting, off by default (`--lum-correction`, capped at
   ±0.15).
7. **Assignment.** By default SciPy `linear_sum_assignment` runs over the whole library, giving
   optimal unique tiles per frame. Before solving, columns are pruned *exactly*: with n cells, a
   cell's optimal tile is always among its own n cheapest (at most n−1 others are taken, so one
   of its n cheapest is free and at least as good), so the union of every cell's n cheapest tiles
   contains an optimum. This is different from the optional top-K pool (`--candidates`), which is
   a heuristic; a top-40 pool measurably hurt quality (see the PoC report).
   `--unique-by location` forbids two variants (rotation, zoom or date) of the same ground
   location in one frame. Locations are base-grid footprints, keyed by the footprint containing
   each tile's centre. It is solved exactly: each location's cost for a cell is its cheapest
   variant, the assignment runs over locations, and each chosen location contributes that
   variant.
8. **Determinism.** There is no randomness. Ties break by tile index, which is ordered by tile id.
   Tile ids are UUIDv5 of scene, grid cell, footprint, stride and prepare version. Manifests record
   algorithm, feature, tiling and prepare versions, weights, library snapshot hash, target hashes
   and an assignment hash.
9. **Storage: SQLite (stdlib) for now.** The tables mirror the spec's `imagery_sources` and
   `satellite_tiles` entities. Geometry is WKT (WGS84) plus SVY21 bounds. This is an interim choice;
   see "Open decisions" in the development plan.
10. **Urban look and spread (`match-v3`).** Bad Apple!! is two-tone, so brightness alone decides
    the ground type. Mapping target white to the brightest 2% picked reclaimed sand and port
    roofs; mapping it to the 80th percentile picks housing estates and urban blocks. The texture
    terms are off by default because a flat target cell has no texture, so they penalised busy
    urban tiles. A water term (`water` × cell brightness × tile water share) keeps turbid water,
    which is as bright as housing, out of light cells. The spread penalty charges each candidate
    for chosen tiles within 1.5 km and, 10× as much, for chosen tiles of the same place. It is
    solved by re-assigning a few rounds against the average crowding so far and keeping the round
    with the lowest true objective. In animation, kept cells' tiles count as fixed crowding.
11. **Animation: sticky cells.** A cell keeps its tile until its target's 4×3 layout blocks have
    moved more than `--sticky` (default 0.08 of the 0..1 luma scale) away from the target the tile
    was chosen for. Only those cells are re-matched, against tiles (or locations) not held by
    kept cells, so frames stay unique. Comparing against the anchor rather than the previous
    frame stops slow drift from accumulating. On Bad Apple!! this matched the layout quality of
    re-solving every frame, ran 6–9× faster, and almost eliminated tile changes where the target
    did not change (see the PoC report). `--sticky off` re-solves every frame; the `temporal`
    weight then damps flicker.
12. **Video encoding.** Frames are never written to disk: RGB24 frames are piped to FFmpeg
    (libx264, CRF 18, yuv420p). The source audio is cut to the rendered span. The animation
    manifest stores a tile table once (provenance per tile) and, per frame, one tile-table index
    per cell plus metrics, which keeps a full-length manifest around tens of MB.


13. **Geomosaic: match land cover, not brightness.** Luminance photomosaics could not keep the
    silhouette readable at coarse grids, and small grids read as a generic mosaic. The geomosaic
    engine (`geo-v1`) instead fills black with vegetation and white with built-up land, choosing
    windows of untouched imagery whose land-cover boundary traces the silhouette's edge. Cost per
    descriptor point is `(1-t)(u+o) + t(1-u)` (t target white share, u urban, o = 0.5 water +
    bare), weighted up to 3x near edges; it is linear in the descriptors, so a frame is a few
    matrix products against all candidates. Land cover is the Sentinel-2 SCL at 20 m: coarse, but
    a real classification. Imagery is never recoloured.
14. **Geomosaic layout and stability.** An 8x8 grid (1.8 km windows at native 10 m/px, zooming out
    to 3.6 km) splits a block into four 16x16 cells only where their mean cost beats the block's
    by 0.04; between frames a split or merge must beat that by a further 0.01. Windows may not
    overlap on the ground (exclusion discs of 0.3x the window width). A seam pass re-picks
    re-matched cells among their 60 best windows to continue neighbours' land cover across shared
    borders and to prefer neighbours' acquisition dates. Sticky cells keep a window until the
    mean change of their target white share exceeds 0.03; a re-matched cell's previous window
    gets a 0.02 discount, so it only moves for a clearly better fit.
15. **Stricter cloud rule for big windows.** The SCL misses small fair-weather clouds, which show
    in 2 km windows. Every window must be 300 m from SCL cloud, shadow and nodata; windows 1.5 km
    or wider must also be 50 m from detected puffs (soft, bluish-white blobs standing above the
    local mean brightness in vegetated surroundings). Stricter variants (500 m, avoiding SCL
    "unclassified") kept under a quarter of the big windows and broke dark frames.
16. **Showcase hosting.** `site/` is a static page served by a Cloudflare Worker with static
    assets at `sg-satellite-studio.thebooleanjulian.dev`. Renders stay out of git, so it is
    deployed from a local clone with `wrangler deploy` (not Workers Builds). A video with new
    windows every frame needs about 5–6 MiB/s for clean satellite texture, over the 25 MiB
    per-asset limit for 10 s. So the videos live in the R2 bucket `sg-satellite-studio-media`
    (binding `MEDIA`, approved by Julian 2026-12-10) as full-quality faststart MP4s, and the
    page plays them with a plain `<video>`. The Worker runs only for `/media/*`: `.mp4` comes
    from R2, which answers byte ranges natively (206); other media files are static assets,
    whose `Range` requests go through the Cache API because static assets reply with a full
    200. (Before R2, each video was a fragmented MP4 in 20 MiB parts fed to MediaSource.)
17. **No carry-over.** By default a geomosaic video shows new places every frame. Before
    matching, the previous frame's windows become ghost discs in the ground-occupancy index, so
    no cell can take a window that overlaps ground shown in the previous frame; then every cell
    is re-matched. This costs about 9 s per frame (every row of the cost matrix, every frame)
    instead of 1.7 s with sticky cells, and the silhouette quality stays about the same.
18. **Monitor.** `monitor.py` draws the labelled mosaic plus a 480 px panel at 1080 px (scaled
    for other heights) with Pillow and the vendored brand fonts. Place names are URA planning
    areas: the area containing the window centre, or "Off <nearest area>" at sea. The featured
    window scores size + how mixed the silhouette is inside it + how mixed its built-up land
    is − its water share, minus a penalty for a planning area featured in the last 15 frames.
    (Picking simply the largest, lowest-cost window chose a uniform forest block in the water
    catchments almost every frame.) It is marked only on the panel map. The land-cover
    thumbnail shows the class colours of the windows (vegetation, built-up, water, bare
    ground). Labels and panel sit on top of the imagery; window pixels are never changed.
19. **Full length in segments.** Matching costs about 9–12 s a frame, so the 6,572-frame
    video takes about 21 h in one process. One process uses about 3 cores and 3.8 GB, so
    segments run in parallel (as many as memory allows) with `--no-monitor --no-audio`,
    then `--replay seg0.manifest.json,…` joins them: it reads every frame's windows from the
    manifests (window rows carry `cand`, the index in the window set) instead of matching,
    and renders one clean video, one monitor video, one manifest and continuous audio. The
    monitor's places-so-far count and heat map, carry-over and the window table run across
    the joins. The one cost: the first frame of a segment does not know the previous
    segment's last frame, so no-carry-over is not enforced at the joins (3 frames).
20. **Videos over 300 MB in R2.** `wrangler r2 object put` uploads at most 300 MB, and the S3
    API would need R2 access keys. So a bigger video is uploaded as 256 MiB byte parts plus a
    `<key>.parts.json` index, and the Worker answers each range by streaming the parts it
    covers into a `FixedLengthStream`. The page still sees one MP4 with byte ranges.
21. **Hop instead of fresh.** Fresh mode (decision 17) met "no two identical frames" by
    replacing every window every frame with one off the previous frame's ground; at 30 fps
    that flickers in still scenes, because each cell jumps to an unrelated colour. Hop still
    re-matches every cell every frame (from cached top-k candidates, so it stays ~2 s a
    frame), but scores candidates with: a ban on windows the cell showed in its last
    `hop_memory` (8) frames (banning only the last one lets a cell strobe between two), a
    `hop_bonus` for windows a same-size neighbouring cell showed last frame (added to the
    candidates with their own cost), and `look_weight` × the change in mean colour from the
    window being replaced. The result is a reshuffle of similar views. A panning variant
    (windows held and slid 1 px a frame) was rejected.
22. **Quadtree layout.** Grids 1, 2, 4, 8 and 16 cells per side. Each frame, cached top-k
    costs are refreshed where the target moved, then each cell splits into four only when
    their mean cost beats its own by `margin` (± `hysteresis` over time). A clean, cloud-free
    window the size of a 1440 × 1080 frame at 10 m/px (14 km) does not exist, so grid 1 uses
    3× and 2× magnification and grid 2 uses 2×, 1.5× and 1×; magnified windows are softer,
    which suits uniform forest or town.
23. **Dark water.** Water is split by appearance: smoothed brightness under 0.28 and blue −
    green under −0.04 (vegetation measures about 0.20 and −0.10; most Singapore water 0.25–0.46
    and −0.02). Dark water costs 0.2 for black, bright water 1 (like built-up land).
24. **Big tiles pick first and split when short.** The layout judges a cell by its best
    window, but hop, the ground rule and the other cells decide which window it gets. Big
    cells have few good windows (a quarter tile needs kilometres of clean forest), so they are
    assigned before smaller ones, and one left with a window over `big_max_cost` (0.10, or
    0.03 above its best) splits for the frame. A uniform frame still gets big tiles when good
    ground is available, never a badly matched one.
25. **Big tiles are judged block by block, not only on average.** A big cell's mean cost
    hides a chunk of silhouette clipping its edge: in v3, quarter tiles that cost 0.05–0.11
    on average left an eighth-of-frame block 20–86% wrong (half a blob, a head's edge, the
    horns at 1:19). A window for a cell above `block_grid` (8) must get every block the size
    of a grid-8 cell at most `block_max` (0.15) wrong, the bar small tiles meet 95% of the
    time. The layout counts only such windows when it decides whether a cell stays whole;
    assignment rules out the others; a cell left without one splits for the frame. Measured on
    the window descriptors (cheap), which track the pixel error closely.

## Dependencies

| Package | Why the standard library is not enough |
|---|---|
| numpy | vectorised feature and cost computation |
| scipy | `linear_sum_assignment` (global assignment), `distance_transform_edt` (cloud buffer) |
| pillow | image I/O, resizing, compositing |
| rasterio | GeoTIFF/COG windowed reads over HTTP, reprojection, rasterisation (bundles GDAL in its wheel; no system GDAL needed) |
| shapely | boundary geometry, intersections, spatial index |
| pyproj | CRS transforms (EPSG:4326 ↔ EPSG:3414) |

Optional external tool: **yt-dlp**, used only by `fetch-video` to download a URL. It is not in
`requirements.txt`: install it yourself, or pass a local file to `extract-frames`. FFmpeg and
ffprobe are required for video.

Dev only: pytest and ruff (lint and format). No type checker is configured yet; that is an open
decision. GeoPandas, OpenCV and requests are not needed so far.
