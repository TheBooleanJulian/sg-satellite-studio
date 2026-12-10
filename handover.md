# Handover

State on 2026-12-11. The geomosaic engine (geo-v1) is on `feature/geomosaic` (PR #5 into `dev`,
not merged). The full-length video (6,572 frames, 219 s, with audio and the data/map monitor)
is live at https://sg-satellite-studio.thebooleanjulian.dev, with its videos in R2. Background:
[docs/poc-report.md](docs/poc-report.md) and decisions 13–20 in
[docs/architecture.md](docs/architecture.md).

## Julian's next steps
- [ ] Watch the v2 previews: `output/geo/v2/open.monitor.mp4` (0:00, the black opening) and
      `output/geo/v2/clip30.monitor.mp4` (0:30, same span as the old live clip)
- [ ] Judge the v2 full render (`output/geo/full2/`, ~4 h, started 2026-12-11), then say whether
      to publish it to R2; then decide which local files to delete
- [ ] Delete the stale window-set caches (see "Disk") whenever convenient
- [ ] Merge PR #5 into `dev` once the render is satisfactory

## Full-length render (2026-12-10)

| | |
|---|---|
| Frames | 6,572 (219 s, 30 fps, 1440 × 1080 mosaic, monitor 1920 × 1080) |
| Pixel agreement | 0.869 mean |
| Distinct windows | 51,114 |
| Windows per frame | 115.6 mean (46.8 big) |
| Matching | ~11 s per frame per process; one process uses ~3 cores and ~3.8 GB |
| Wall time | 4 segments, 2 at a time (RAM is the limit): ~11 h, then a ~1 h `--replay` join |
| Carry-over | 0, except one frame at two segment joins (frame 1650: 12 windows, 4950: 14) |
| R2 | monitor 1,254 MiB, clean 1,041 MiB (CRF 21), each 5 parts of 256 MiB + `.parts.json` |

How it was made (from the repo root, with the `.venv` Python):
```bash
sh output/geo/full/run_segments.sh        # 4 segments, --no-monitor --no-comparison --no-audio
python -m sg_satellite.cli geomosaic --name bad-apple --no-comparison \
  --replay output/geo/full/seg0.manifest.json,...,output/geo/full/seg3.manifest.json \
  --output output/geo/full/bad-apple.mp4
python scripts/publish_site.py output/geo/full/bad-apple.mp4 --stills output/geo/stills
cd site && npx wrangler deploy
```

## Known problems (Julian's review, 2026-12-11)
1. **Flicker.** In fully (or mostly) black or white stretches, every tile changes every frame
   to satisfy the no-carry-over rule. At 30 fps that flicker is hard on the eyes.
2. **Blue water reads wrong.** Black is drawn with vegetation, but water scores half a mismatch
   for black, so when vegetation runs short (fresh mode bans the previous frame's ground) bright
   blue sea fills black areas. Frame 17 (the opening black screen) does not read as black at
   all. Water that is as dark and green as vegetation is fine; bright blue water is not.
3. **Too many tiles in uniform frames.** A uniform black or white frame is still cut into 64+
   badly matched windows. A few big windows of one land cover (down to one window for the
   whole frame) would read better.

## v2 engine (2026-12-11): fixes for the three problems
- **Flicker:** motion `drift` (default). A window stays while its target holds and pans 1 px a
  frame; it is replaced when the silhouette moves there or after a staggered 300 m pan, and its
  own cell is penalised for taking it again. No two frames are identical (carry-over 0), and
  only ~30–50 windows change per frame instead of all ~120.
- **Blue water:** land cover lc-5 splits water. Dark green water still counts as black (cost
  0.2); bright blue water counts as wrong for black.
- **Too many tiles:** quadtree layout over 1, 2, 4, 8, 16 cells per side. An all-black or
  all-white cell stays whole while its best window is at most 8% wrong. The black opening is
  now 4 big forest windows (no clean 14 km window is pure forest: the best is 19% wrong).
- Previews: 0:00 → 0.910 agreement, 0:30 → 0.899; ~2 s per frame (cached costs), so the full
  length is one ~4 h process with no segment joins.

## Local files (all git-ignored)

| Path | Size | What it is | Keep? |
|---|---|---|---|
| `output/geo/full/seg*.manifest.json` | 41 MB | Every frame's chosen windows: the 21 h of matching. `--replay` rebuilds both videos from them in ~1 h | Keep until the next render replaces them |
| `output/geo/full/seg*.mp4` | 1.5 GB | Each segment's clean video (no audio, no monitor); only a by-product of matching | Delete |
| `output/geo/full/bad-apple.*` | 3.3 GB | Full-quality masters (CRF 18) + joined manifest, posters | Keep to republish without re-joining |
| `output/geo/full/publish/` | 2.3 GB | The CRF 21 encodes uploaded to R2; `publish_site.py` re-creates them | Delete |
| `output/geo/publish/` | 122 MB | Same, for the old 10 s clip (no longer in R2) | Delete |
| `output/geo/clip.*` | ~200 MB | The 10 s clip from 0:30, replaced by the full video | Optional |
| `output/geo/probe.*`, `test1s.*`, `wdev*.log`, `*check*`, `cloudtest.png`, `cmp*.jpg` | ~45 MB | One-off checks | Delete |
| `output/exp/` | ~3 GB | Caches and images from experiments before geo-v1; nothing reads them | Delete |

## Disk
`data/processed/geomosaic/` holds window-set caches keyed by land-cover version and settings.
The current ones end in `cc4aae3c78dd` (8 × 8) and `915e1901fae7` (16 × 16), `.npz` + `.json`.
The other ~1.8 GB are stale. A land-cover change (bumping `LANDCOVER_VERSION`) makes new ones;
missing caches are rebuilt (~8 min per grid).

## Reproduce locally
```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/Scripts/python.exe -r requirements-dev.txt
.venv/Scripts/python.exe -m sg_satellite.cli ingest --max-scenes 4 --max-cloud 15
.venv/Scripts/python.exe -m sg_satellite.cli fetch-video --url "https://youtu.be/FtutLA63Cp8" --name bad-apple
.venv/Scripts/python.exe -m sg_satellite.cli extract-frames --name bad-apple
.venv/Scripts/python.exe -m sg_satellite.cli geomosaic --name bad-apple --start 30 --duration 10 --output output/geo/clip.mp4
```
