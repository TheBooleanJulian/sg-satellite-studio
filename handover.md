# Handover

State on 2026-12-21. The geomosaic engine is merged to `main` as 0.3.0. The **v4** render
(v3 plus the block rule, made by re-matching only v3's failing frames) is live at
https://sg-satellite-studio.thebooleanjulian.dev since 2026-12-21, with stills re-made by the
current engine (`output/geo/stills5`). The videos are in R2 and are uploaded by hand, since
merging deploys nothing. Background: [docs/poc-report.md](docs/poc-report.md) and decisions
13–25 in [docs/architecture.md](docs/architecture.md).

## Julian's next steps
- [x] Publish v3 (2026-12-13: monitor 1,223 MiB, clean 1,014 MiB, CRF 21, in R2 parts)
- [x] Publish v4 (2026-12-21)
- [ ] Decide which local files to delete (table below)
- [ ] Delete the stale window-set caches (see "Disk") whenever convenient

## Renders

| | v1 (fresh) | v2 (hop) | v3 (big-tile split) | v4 (block rule, live) |
|---|---|---|---|---|
| Folder | `output/geo/full` | `output/geo/full2` | `output/geo/full3` | `output/geo/full4` |
| Motion | fresh | hop | hop | hop |
| Pixel agreement | 0.869 | 0.902 | 0.935 | **0.936** |
| White IoU | — | 0.722 | 0.797 | **0.802** |
| Tiles per frame | 115.6 | 113.5 | 177.5 (19.5 big) | 183.7 (19.8 big) |
| Distinct windows | 51,114 | 44,128 | 48,591 | 48,773 |
| Tiles > 35% wrong | — | 189 (0.03%) | 130 of 1.17 M (0.01%) | — |
| Quarter tiles > 15% wrong | — | 1,176 of 2,236 | 1 of 1,669 | every big tile passes the block rule |
| Carry-over | 1 frame at 2 segment joins | 0 | 0 | 0 |
| Wall time | ~12 h (4 segments + join) | 6.3 h | 18.6 h (9.3 s a frame) | 8.3 h (patch 7.1 h, 2,631 frames; replay 1.1 h) |

v3 is slower because poorly matched big tiles now split, giving more small tiles. More of
those use up their candidate lists, so the full-row fallback runs more often. The fallback
is vectorised (decision 24), and dense stretches still take about 10 s a frame.

v4 re-matched only the frames of v3 whose big tiles break the block rule (decision 25), then
re-rendered the video from the merged manifest:
```bash
python -m sg_satellite.cli geomosaic-patch --name bad-apple \
  --manifest output/geo/full3/bad-apple.manifest.json --output output/geo/full4/bad-apple.replay.json
python -m sg_satellite.cli geomosaic --name bad-apple --no-comparison \
  --replay output/geo/full4/bad-apple.replay2.json --output output/geo/full4/bad-apple.mp4
```
(`replay2` re-patched the 2 frames a since-fixed stale-target bug let through.)

How v4 was published (from the repo root, with the `.venv` Python). Afterwards, check range
requests on `/media/monitor.mp4`, including one across a 256 MiB part boundary:
```bash
python -m sg_satellite.cli geomosaic --name bad-apple --stills 2250,3240,6500 --output output/geo/stills5
python scripts/publish_site.py output/geo/full4/bad-apple.mp4 --stills output/geo/stills5
cd site && npx --yes wrangler@4 deploy
```

Re-render v3 (one process, ~3 cores, ~4 GB):
```bash
python -m sg_satellite.cli geomosaic --name bad-apple --no-comparison \
  --output output/geo/full3/bad-apple.mp4
```

## Time spent
| | Hours | Notes |
|---|---|---|
| Hands-on working sessions | ~16 | 7–21 December 2026: spec to engine, four renders, reviews, site |
| Rendering, full videos | ~45 | v1 ~12 h, v2 6.3 h, v3 18.6 h, v4 8.3 h (one desktop PC) |

Hands-on time counts the stretches of the working sessions without a 30-minute gap. Previews,
stills and window-set builds come on top of the rendering figure. Update this table, the README
and the "Making of" section of `site/public/index.html` together.

## Julian's review history
- 2026-12-11, v1: (1) flicker in still black/white stretches; (2) bright blue water drawn as
  black; (3) too many tiles in uniform frames. Fixed in v2 by hop motion, lc-5 dark water
  and the quadtree.
- 2026-12-12, v2: some frames had a giant quarter tile that matched badly (airfield, sand,
  pale reservoir in black areas). Cause: the layout judged a big cell by its best window, but
  hop gave it one far down the list (best 0.06, shown 0.22 on average). Fixed in v3: big
  cells pick first and split when left with a window over 0.10.

## Local files (all git-ignored)

| Path | Size | What it is | Keep? |
|---|---|---|---|
| `output/geo/full4/bad-apple.*` | 3.3 GB | v4 masters (CRF 18, the live videos' source) + replay manifests | Keep |
| `output/geo/full4/publish/` | ~2.3 GB | v4 CRF 21 encodes now in R2; `publish_site.py` re-creates them | Delete |
| `output/geo/stills5/` | 3 MB | live stills (v4 engine) | Keep |
| `output/geo/v4clip/`, `stills4/` | ~150 MB | v4 check clip (0:43–0:46) and the ten reported frames | Delete |
| `output/geo/full3/bad-apple.manifest.json` | — | v3 manifest, the source `geomosaic-patch` read | Optional |
| `output/geo/full3/bad-apple*.mp4` | 3.1 GB | v3 masters (no longer live) | Delete |
| `output/geo/full3/publish/` | 2.2 GB | v3 CRF 21 encodes now in R2; `publish_site.py` re-creates them | Delete |
| `output/geo/stills/`, `stills3/` | 6 MB | old stills (9 Dec engine, v3), replaced by `stills5/` | Delete |
| `output/geo/full2/` | 3.2 GB | v2 masters + manifest + scan results | Delete |
| `output/geo/full/seg*.manifest.json` | 41 MB | v1 segment manifests (`--replay`) | Delete |
| `output/geo/full/seg*.mp4` | 1.5 GB | v1 segment videos, a by-product | Delete |
| `output/geo/full/bad-apple.*` | 3.3 GB | v1 masters (no longer live) | Delete |
| `output/geo/full/publish/` | 2.3 GB | v1 CRF 21 encodes in R2 | Delete |
| `output/geo/publish/` | 122 MB | old 10 s clip encodes | Delete |
| `output/geo/hop/`, `v2/`, `v3/` | ~630 MB | 10 s previews of each engine step | Delete |
| `output/geo/clip.*` | ~200 MB | old 10 s clip from 0:30 | Optional |
| `output/geo/probe.*`, `test1s.*`, `wdev*.log`, `*check*`, `cloudtest.png`, `cmp*.jpg` | ~45 MB | one-off checks | Delete |
| `output/exp/` | ~3 GB | pre-geo-v1 experiment caches | Delete |

## Disk
`data/processed/geomosaic/` (2.8 GB) holds window-set caches keyed by land-cover version and
settings. The current (lc-5) ones are `set_1_…_b4241cee1090`, `set_2_…_f5278dfad89d`,
`set_4_…_3c4e88e916b7`, `set_8_…_2a76e4a68c43` and `set_16_…_4ff31162d267` (`.npz` + `.json`,
~570 MB). The other ~2.2 GB are stale. Missing caches are rebuilt (~4 min per grid).

## Reproduce locally
```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/Scripts/python.exe -r requirements-dev.txt
.venv/Scripts/python.exe -m sg_satellite.cli ingest --max-scenes 4 --max-cloud 15
.venv/Scripts/python.exe -m sg_satellite.cli fetch-video --url "https://youtu.be/FtutLA63Cp8" --name bad-apple
.venv/Scripts/python.exe -m sg_satellite.cli extract-frames --name bad-apple
.venv/Scripts/python.exe -m sg_satellite.cli geomosaic --name bad-apple --start 40 --duration 10 --output output/geo/clip40.mp4
```
