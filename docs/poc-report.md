# Proof-of-concept report: Milestones 1–4 (2026-12-07, updated 2026-12-08)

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

## 7. Recommended next steps

1. Decide the look: unique tiles (default) or unique places. A soft geographic-spread penalty,
   between the two, is not built yet.
2. Optional: 2–4 more clear scenes, mainly to add bright tiles (fewer repeats) and fill the 2% gap.
3. Milestone 5: a map of where each frame's tiles come from (the manifest already has it).
4. Resume support for long renders, if 45 minutes ever becomes a problem.
