# Proof-of-concept report: Milestones 1–4 (2026-12-07, updated 2026-12-09)

**Question:** can real Singapore satellite imagery produce a convincing photomosaic?
**Answer:** yes. At 24×24 to 32×32 cells, single-frame silhouettes are clearly recognisable
(sections 2 and 5), and so is the full 3:39 Bad Apple!! render (section 6, mean layout r 0.963).
Every cell traces to a real 480×270 m patch of Singapore.

## 1. Tile library (`sg-s2`)

| Measure | Value |
|---|---|
| Source | 4 Sentinel-2 L2A scenes, MGRS 48NUG, 2023-03-16 to 2026-03-25, 10 m native |
| Footprint | 480 × 270 m (48 × 27 native px), SVY21 global grid, no overlap |
| Footprints inside the boundary (≥ 25% overlap) | 6,315 |
| Footprints with an accepted tile | **6,188 (98.0%)**, all 55 planning areas |
| Island coverage (tiles touching) | Western Islands 405, North-Eastern Islands 472, Southern Islands 74 |
| Rejections, all scenes | 8,730 cloud/invalid, 10,340 superseded by a cleaner date, 2 nodata |
| Mean luma (p2 / p50 / p98) | 0.14 / 0.41 / 0.79 |
| Water-dominated tiles (> 50% water) | 690 |

![Library atlas](poc/library-atlas.jpg)
*Every accepted tile drawn at its true location; red marks footprints with no usable tile.
Contains modified Copernicus Sentinel data 2023, 2025, 2026.*

Luminance extremes are real ground, not artefacts:
- **Darkest:** dense forest (Central Catchment, Pulau Tekong) and deep water.
- **Brightest:** Tuas and Changi East reclamation sand, Tuas port container stacks, industrial roofs.
  I inspected a contact sheet of the 24 brightest tiles. Two showed light haze over sand; none
  were bright cloud.

## 2. Single-frame result

Target: a synthetic black-and-white test card (`tests/fixtures/targets/silhouette_card.png`) with a
figure, an apple and a luminance ramp. Bad Apple!! itself is not bundled because it is copyrighted.
Output: 1920×1080, 32×32 grid, pad fit, 1,024 distinct tiles. Assignment hash
`c3a2e7b8…` is identical across runs and across colour/greyscale renders.

| Grid | 960×540 m library (1,557 tiles): layout r | 480×270 m library (6,188 tiles): layout r | Match time (480 m) |
|---|---|---|---|
| 12×12 | 0.889 | 0.935 | 0.10 s |
| 24×24 | 0.866 | 0.947 | 0.74 s |
| 32×32 | 0.799 | 0.927 | 2.07 s |
| 48×48 | does not fit (too few tiles) | 0.880 | 10.1 s |

*`layout r` is the Pearson correlation between target and chosen-tile 4×3 block luma over all
cells; it measures how well shape is reproduced. It is not a percentage match. See
`metric_definitions` in each manifest.*

![Grid sweep](poc/grid-sweep.jpg)

### Visual-quality assessment

These judgements come from looking at the outputs, not only from the metrics.
- **12×12 (the spec's default size class):** the shapes do not read. At this size the mosaic is
  "a grid of nice satellite pictures", which fails the spec's recognisability test.
- **24×24 and 32×32 with 480 m tiles:** the figure's head, raised arm and body, and the apple with
  its stem and leaf, are clearly recognisable at a glance. Edges are jagged at cell scale but
  follow the outline, thanks to the 4×3 sub-cell layout term. Dark regions read as forest and
  water; light regions as sand, port and industrial land.
- **Greyscale render** (same tiles, desaturated) reads closer to the black-and-white source. Colour
  is still recognisable and more "obviously satellite". Both are options; colour is the default.
- **48×48:** sharper outline, but white areas look patchier. 2,304 unique tiles per frame exhaust
  the bright tiles, so mid-grey ground fills in.
- **The luminance ramp** is reproduced as forest → water → urban → sand: a real gradient made of
  real places.

![Greyscale render](poc/silhouette-32x32-grayscale.jpg)

The contact sheet (`*.contact-sheet.png`) lists every selected tile with its id, centroid and date.
An excerpt:

![Contact sheet excerpt](poc/contact-sheet-excerpt.jpg)

## 3. Benchmarks

Measured on a 16-thread AMD Zen 3 desktop running Windows 10 with Python 3.12. Library: 6,188 tiles;
grid 32×32; frame 1920×1080. No targets are promised; these are measurements.

| Measure | Result |
|---|---|
| Tile feature extraction (PNG decode → features) | 1,462 tiles/s |
| Cost matrix (1,024 × 6,188) + top-40 retrieval | 960 ms |
| Global assignment, whole library (LSA) | 1,454 ms, total cost **228.83** |
| Global assignment over top-40 union | 436 ms, total cost 279.37 (worse) |
| Greedy unique baseline | 337 ms, total cost 230.42 |
| Composition per frame (cold / warm tile cache) | 275 ms / 46 ms |
| 100 frames, target + match + compose, no encode | 191 s: match 180 s, compose 5 s, target 6 s |
| Peak memory (whole benchmark run) | 393 MB |
| Scene ingest (download window + reproject) | ~31 s + ~5 s per scene |
| Library build (4 scenes) | ~1 min |

**Does global assignment justify its cost?** Partly. Whole-library LSA is provably optimal and beats
greedy by only 0.7% on total cost, with a slightly higher layout r (0.927 vs 0.925), and takes 4×
longer. The important finding is the opposite case: restricting LSA to each cell's top-40
candidates was 21% *worse* than greedy. When 1,024 cells compete for a few hundred bright tiles, the
candidate union is too narrow. The default is therefore whole-library LSA.

**Temporal behaviour (synthetic 100-frame run, reuse = 0.02, temporal = 0.02):** 2,439 distinct tiles
were used. Static regions (the pillarbox bars) keep the same tile across all 100 frames, which is
the intended anti-flicker effect. Flicker has not yet been judged on real video.

## 4. Imagery gaps and constraints

1. **10 m GSD limits detail.** At 480 m footprints a tile is only 48×27 px, so individual buildings
   are a few pixels. It reads as satellite imagery, but soft. Higher resolution is the largest
   possible upgrade, since it would allow smaller footprints and more tiles without upscaling. It
   needs licensed imagery; none is verified yet.
2. **Bright-tile scarcity.** Only about 600 tiles have luma above 0.6, which limits uniqueness on
   mostly-white frames. Bad Apple has many. Options: allow controlled within-frame duplicates on
   white-heavy frames, add more scenes, or use smaller footprints (which trades away detail).
3. **Cloud shadows** missed by SCL over water and thin haze over sand. These are mitigated by the
   300 m buffer, not eliminated.
4. **One scene dominates** (5,490 of 6,188 tiles from 2026-03-25), because it was the cleanest. The
   mix of dates is recorded per tile.
5. **127 footprints (2%) have no usable tile**, mostly on the coast and Pulau Tekong.
6. **Licensing:** Copernicus data is free and open but requires attribution, which is carried in
   every manifest. Bad Apple!! video and audio must come from the user, who is responsible for
   rights. The NUS 2023 mosaic is excluded (non-commercial terms).

## 5. Follow-up (2026-12-08): tile zoom/rotation and real Bad Apple!! frames

Bad Apple!! was fetched locally with `fetch-video` (480×360, 30 fps, 3:39) and decoded with
`extract-frames` into 6,572 timestamped frames in 12 s. Frames and renders are not committed
(copyright). Two real frames were tested at 32×32, 1920×1080:
- **Frame 3240:** white figure on black.
- **Frame 6500:** black figure holding the apple, on white. Its large white area is the hard case.

| Library | Tiles | Frame 3240 layout r / lum err | Frame 6500 layout r / lum err | Match time / frame |
|---|---|---|---|---|
| `sg-s2` (base: zoom 1, 0°) | 6,188 | 0.958 / 0.031 | 0.901 / 0.073 | ~3–4 s |
| `sg-s2-r4` (rotations 0/90/180/270) | 24,776 | 0.982 / 0.009 | 0.955 / 0.031 | ~10 s (6 s with `--candidates 200`) |
| `sg-s2-z3` (zooms 0.5/1/2) | 32,171 | 0.989 / 0.008 | 0.971 / 0.025 | ~13 s |

Times were measured while another library build was running, so they are pessimistic.

What I saw by eye:
- **Base:** recognisable. The white field is patchy because there aren't enough bright tiles.
- **Rotations:** clearly better. The white field is brighter and more even, the silhouette edge is
  cleaner, and full 10 m detail is kept. The cost: the same bright places, such as Tuas port's
  container rows, recur in different orientations within a frame. Uniqueness is per tile, not per
  patch of ground.
- **Zooms:** the best metrics, but the matcher picks zoomed-in (240×135 m, 24×14 px) tiles for 87%
  of cells because they are more uniform. They are upscaled about 2.5× on display, so the mosaic
  looks smoother but blurrier and less "satellite". Zoom-out tiles (960 m) are rarely chosen.
- **Recommendation for the showcase:** a rotation library at zoom 1, plus a per-location
  uniqueness option (one variant per footprint per frame) to remove visible near-repeats. That
  option is not built yet; it is Milestone 3 work.

Library builds: base ~1 min, 4 rotations ~5 min (24,776 tiles, 309 MB), 3 zooms ~8 min
(32,171 tiles, 401 MB).

## 6. Milestone 3–4 (2026-12-08): animation

### Matching modes on a real clip
Bad Apple!! from 0:30, 4 s (120 frames), rotation library `sg-s2-r4` (24,776 tiles), 32×32 grid,
1920×1080. Flicker is counted per frame: *tile changes* are cells whose tile changed; *unwarranted*
changes are tile changes in cells whose target did not change since the previous frame (layout
change ≤ 0.02).

| Mode | layout r | lum err | tile changes | unwarranted | s/frame |
|---|---|---|---|---|---|
| Sticky 0.08, unique tiles (default) | 0.955 | 0.030 | 88.8 | 0.09 | 0.39 |
| Sticky 0.08, unique places | 0.917 | 0.060 | 89.0 | 0.08 | 0.58 |
| Sticky 0.04, unique places | 0.917 | 0.059 | 93.6 | 0.05 | 0.41 |
| Re-solve every frame, temporal 0.02, unique places | 0.918 | 0.059 | 75.7 | 2.97 | 3.42 |

On average 101 of 1,024 cells changed target per frame.

What this shows:
- **Sticky cells cost no quality.** Layout r matches re-solving every frame (0.917 vs 0.918) at
  6–9× the speed, and stray changes in still areas drop from about 3 per frame to under 0.1.
  Re-solving makes fewer changes in total only because its temporal bonus holds tiles in moving
  cells too.
- **Place uniqueness is expensive.** Banning a second rotation of the same place halves the pool
  of bright tiles (about 600 bright places), so luminance error doubles. By eye, its white areas
  are greyer with some water tiles. Unique tiles gives a brighter, cleaner silhouette, but the
  same bright places, mainly Tuas container rows, recur in other orientations. Unique tiles is
  the default; `--unique-by location` is there for a more varied look.

### Full video
`animate --name bad-apple --library sg-s2-r4` (all defaults): 6,572 frames, 3:39, 1920×1080 at
30 fps with the source audio. The render took 45 minutes on the 16-thread desktop.

| Measure | Result |
|---|---|
| Time per frame | 0.41 s: target 0.09, match 0.32, compose 0.007 (+ x264 in parallel) |
| Distinct tiles used over the video | 10,030 of 24,776 |
| Mean layout r (6,468 frames; 104 flat frames have none) | **0.963** (10th percentile 0.939) |
| Mean luminance error | 0.021 (90th percentile 0.037) |
| Cells re-matched per frame | 120 of 1,024 on average; 0 on still frames |
| Unwarranted tile changes per frame | 0.55 on average |
| Outputs | MP4 274 MB (CRF 18), comparison MP4 104 MB, manifest 79 MB |

The lowest layout r values (frames 4595–4598, r ≈ 0) are near-black fade frames where shape
correlation is meaningless. By eye: silhouettes, hair and thin props (a scythe, an arm) read
clearly at full speed; black areas are a calm forest texture; the stray changes mostly come from
sticky anchors catching up after slow drift. Renders are not committed or published (copyright).

## 7. Urban look, spread penalty and an adaptive layout (2026-12-09)

Feedback on the full render: it looked like "sand and trees", with little of Singapore's urban
fabric, and 1,024 small tiles read as a generic mosaic rather than satellite images of places.

### Why it was sand and trees
An approximate land-cover split (`scripts/landcover.py`: water from the mask, green-dominant as
vegetation, bright and smooth as bare, else built-up) of the full render: 63% of cell-frames were
vegetation, 28% built-up, 7% water, 3% bare. The library itself is 45% built-up and 43%
vegetation. Two causes:
1. Target white mapped to the brightest 2% of the library, which is reclaimed sand, port and
   industrial roofs.
2. The contrast, texture, edge and histogram terms compare a tile with a flat target cell, so
   they penalised exactly the busy tiles that make a city recognisable.

Five real frames, 32×32, rotation library:

| Variant | layout r | built-up | vegetation | water |
|---|---|---|---|---|
| match-v2 defaults | 0.961 | 29% | 62% | 6% |
| texture terms off | 0.961 | 30% | 61% | 7% |
| texture off, white → 80th percentile | 0.963 | 31% | 61% | 8% |
| ... plus water-in-light-cell term (match-v3) | 0.961 | 34% | 62% | 4% |

The class shares move little because black covers about 60% of these frames, but the light areas
change completely: they go from sand and container yards to red-roofed estates, HDB blocks and
industrial estates, and the water term removes teal water tiles from them. By eye, it now reads
as Singapore, with the silhouette as clear as before.

### Spread penalty
Same five frames, match-v3 terms, spread radius 1.5 km. *Neighbours* is the mean number of other
chosen tiles within 1.5 km of each chosen tile; *repeats* counts cells whose place appears more
than once (any rotation); time is for a full re-solve of every cell.

| spread | same-place × | layout r | lum err | repeats | neighbours | planning areas | s/frame |
|---|---|---|---|---|---|---|---|
| 0 | – | 0.961 | 0.007 | 947 | 41.4 | 40 | 6 |
| 0.002 | 1 | 0.937 | 0.011 | 910 | 14.0 | 46 | 19 |
| 0.005 | 1 | 0.912 | 0.015 | 916 | 12.8 | 48 | 18 |
| 0.02 | 1 | 0.827 | 0.032 | 955 | 15.1 | 47 | 15 |
| **0.002** | **10** | **0.924** | 0.013 | 795 | 15.2 | 47 | 16 |
| 0.002 | 30 | 0.900 | 0.018 | 695 | 15.4 | 47 | 16 |

The default is 0.002 with same-place × 10. Spreading is cheap in quality up to that point; past it
the shape degrades without spreading further. Repeats cannot go much lower at this grid size:
about 600 dark cells per frame against too few distinct dark places, so rotations of the same
forest get reused. In animation it works better, because kept cells already occupy places: on
the 10 s clip from 0:30 the defaults gave layout r 0.950, neighbours 11, repeats 538 and 49
planning areas per frame, at 0.73 s per frame.

### Prototype: adaptive layout
To make tiles read as places, flat regions can use large tiles and only edges small ones. A
library with zooms 0.25, 0.5 and 1 (1,920 m, 960 m and 480 m wide; 32,582 tiles with 4
rotations) and a quadtree split (a 240×135 px block becomes one tile if its target luma std is ≤
0.05, else four 120×68 blocks, else 60×34 cells) gave:

| Frame | Tiles | Area in 1.9 km / 960 m / 480 m tiles | Repeats |
|---|---|---|---|
| 2250 | 430 | 50% / 15% / 35% | 183 |
| 3240 | 205 | 75% / 13% / 12% | 88 |
| 6500 | 259 | 69% / 14% / 18% | 129 |

By eye, individual places are recognisable: reservoirs, offshore islands, runways, estates and
industrial grids, and the figure still reads. Some 1.9 km tiles show small clouds that pass the
95% valid-pixel rule; large tiles would need a stricter rule. Not yet built into the engine or
the animation (prototype script only; renders are local).

## 8. Geomosaic: land-cover matching (2026-12-09)

Direction from review: the animation's edges should be real natural and urban edges, with black
as trees and white as built-up land, in coarse blocks "between 4×4 and 16×16", with no tone
blending or overlay, and without the letterbox bars a 16:9 canvas put around the 4:3 source.

**Approach.** Matching moved from brightness to land cover (`geomosaic`, engine `geo-v1`). Each
frame is reduced to a white-share map and an edge map on a canvas in the source aspect
(1440×1080). Sentinel-2's SCL gives urban, vegetation, water and bare ground per 10 m pixel.
Candidate windows are every clean position × 16 rotations × 4 zoom-outs (1, 0.85, 0.7, 0.5) of
4 scenes, each described by smoothed urban and "neither" shares on a point grid. A cell's cost is
linear in that descriptor, so a frame is a few matrix products against all candidates.

**Grid size** (prototype, one scene, pixel agreement between the urban pixels of the render and
the frame's white pixels, three frames):

| Grid | 2×2 | 4×4 | 8×8 | 12×12 | 16×16 | 32×32 | 64×64 |
|---|---|---|---|---|---|---|---|
| Agreement | 0.67–0.76 | 0.79–0.85 | 0.89–0.92 | 0.90–0.94 | 0.91–0.92 | 0.94–0.96 | 0.88–0.92 |

At 4×4 the figure is lost; from 32×32 up the windows are too small to read as places. The
adaptive layout splits an 8×8 block into four 16×16 cells only where that clearly fits better.

**Engine results** (4 scenes; 104,160 big and 707,938 small candidate windows after the cloud rules):

| Frame | Windows (big) | Pixel agreement | White IoU | Match time |
|---|---|---|---|---|
| 2250 | 169 (29) | 0.925 | 0.817 | 6.6 s |
| 6500 | 118 (46) | 0.892 | 0.865 | 7.2 s |
| 3240 | 109 (49) | 0.933 | 0.735 | 5.1 s |

The prototype needed about 60 s per frame; the engine keeps descriptors in float32 and computes
each cell's costs once.

**Clouds.** The SCL misses small fair-weather clouds, which showed in 1.8 km forest windows. A
puff detector (soft, bluish-white blobs above the local mean, 3×3 opening, vegetated
surroundings) finds them at about 1.2 s per scene. Windows 1.5 km or wider must be 50 m from a
puff. Stricter rules cost too much: adding 500 m from SCL cloud and avoiding SCL "unclassified"
left 20,486 big windows and dropped frame 3240 to 0.733 agreement. Small urban windows can still
show a small cloud, because the detector only looks over vegetation.

**10 s clip from 0:30** (300 frames, 1440×1080, sticky 0.03):

| Metric | Value |
|---|---|
| Pixel agreement (mean / min) | 0.899 / 0.879 |
| White IoU (mean) | 0.860 |
| Windows per frame (big) | 127 (43) |
| Re-matched cells / window changes per frame | 46 / 41 |
| Distinct windows in the clip | 5,711 |
| Match time per frame | 1.7 s (9.4 min for the clip, render included) |

By eye, the figure reads clearly as Bad Apple!! and every block reads as a real place: estates,
industrial grids, runways, reservoirs and the central forest. Seams between neighbouring forest
blocks remain visible where dates differ; the seam pass moves about 13 cells per frame toward
continuous land cover and shared dates.

**Showcase.** The clip and side-by-side comparison are live without audio at
https://sg-satellite-studio.thebooleanjulian.dev (static assets on a Cloudflare Worker; the
Worker only answers byte-range requests for video).

### Monitor and no carry-over (2026-12-10)
Review asked that no two consecutive frames share a tile, for place-name labels, and for
data and map monitors like other "every frame is a real place" videos. Same 10 s clip, with
every window new each frame and none on the previous frame's ground:

| Metric | Sticky cells | No carry-over |
|---|---|---|
| Pixel agreement | 0.899 | 0.867 |
| White IoU | 0.860 | 0.818 |
| Windows carried over per frame | ~80 | 0 |
| Distinct windows in the clip | 5,711 | 9,312 |
| Time per frame (monitor included) | 1.9 s | 11.8 s |

The silhouette still reads clearly; fit drops a little because each frame's best windows are
blocked in the next. The monitor video is 1920×1080 with audio. The web encode needs about
6 MiB/s, so it is published in 20 MiB parts played through MediaSource.

## 9. Recommended next steps

1. Full-length render (about 21 h at the no-carry-over pace, 3.5 h with sticky cells); a
   full-length web version would need R2 (several GB) rather than static assets.
2. Seams: colour-match is off the table (no tone change), so prefer same-date neighbours more
   strongly or add more clear scenes so same-date windows exist for more shapes.
3. Extend the puff detector to urban surroundings for small windows.
4. Milestone 5: a map of where each frame's windows come from (the manifest already has it).
