# Proof-of-concept report: Milestones 1–2 (2026-12-07)

**Question:** can real Singapore satellite imagery produce a convincing photomosaic?
**Answer:** for a single high-contrast frame, yes. At 24×24 to 32×32 cells, silhouettes are clearly
recognisable, and every cell traces to a real 480×270 m patch of Singapore. A real animated
sequence has not been tested yet (Milestone 3).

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

## 5. Recommended next steps

1. Milestone 3: render a short segment of the real Bad Apple!! that you supply, and judge
   recognisability and flicker on real motion.
2. Speed up matching (currently 1.8 s/frame) before the full ~6,500-frame run.
3. Decide on within-frame duplicate policy for white-heavy frames, after seeing real frames.
4. Optional: ingest 2–4 more clear scenes to fill the 2% gap and diversify dates.
