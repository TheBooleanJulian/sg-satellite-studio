# SG Satellite Studio

Turns an animation into a photomosaic built from **real, traceable Sentinel-2 satellite imagery of
Singapore**. Every cell of every output frame records the tile it used, where on the ground that
tile is, which scene and date it comes from, and under what licence. The first showcase is
"Bad Apple!! — Singapore Satellite Edition".

**Status:** Milestones 0–2 are done (setup, satellite data foundation, single-frame proof of
concept). There is no video pipeline or web UI yet; see [docs/development-plan.md](docs/development-plan.md).

![Target vs. mosaic](docs/poc/silhouette-32x32-comparison.jpg)
*Left: synthetic test target. Right: 32×32 mosaic of 1,024 distinct Singapore tiles.
Contains modified Copernicus Sentinel data 2023, 2025, 2026.*

## Quick start

Requires Python 3.12. No API keys are needed: both data sources are anonymous.

```bash
# Windows (Git Bash) paths shown. On Linux/macOS use .venv/bin/python.
uv venv --python 3.12 .venv            # or: py -3.12 -m venv .venv
uv pip install --python .venv/Scripts/python.exe -r requirements-dev.txt   # or: .venv/Scripts/python -m pip install -r requirements-dev.txt

PY=.venv/Scripts/python.exe
$PY -m sg_satellite.cli doctor                    # environment, data and network check
$PY -m sg_satellite.cli fetch-boundary            # URA planning areas (data.gov.sg)
$PY -m sg_satellite.cli search                    # list candidate Sentinel-2 scenes
$PY -m sg_satellite.cli ingest --max-scenes 4     # download the Singapore window of 4 scenes (~50 MB each), reproject to SVY21
$PY -m sg_satellite.cli build-library             # cut 480x270 m tiles, extract features -> library "sg-s2"
$PY -m sg_satellite.cli coverage                  # stats + footprint GeoJSON + atlas PNG in output/
$PY -m sg_satellite.cli mosaic --input tests/fixtures/targets/silhouette_card.png --output output/poc/card.png
$PY -m sg_satellite.cli benchmark                 # output/benchmark.json
```

`mosaic` writes the PNG plus `.manifest.json` (settings, versions, hashes, every cell with its tile,
coordinates, scene, date and licence), `.assignments.csv`, `.contact-sheet.png` and `.comparison.png`.
Useful options: `--grid 24x24`, `--render-mode grayscale`, `--fit pad|crop|stretch`,
`--duplicates allow`, `--weights luminance=1,layout=0.75`, `--lum-correction 0.3`.

## Tests and checks

```bash
$PY -m pytest                # offline unit + integration tests (synthetic fixtures)
$PY -m pytest -m network     # live check against Earth Search
.venv/Scripts/ruff.exe check . && .venv/Scripts/ruff.exe format --check .
```

## Data and outputs

All local and git-ignored: `data/boundaries/`, `data/source/` (raw provider windows),
`data/processed/scenes/` (reprojected scenes), `data/processed/libraries/<name>/` (tiles, previews,
`catalog.sqlite`, `features.npz`, `library.json`) and `output/`. Set `SGS_DATA_DIR` to move the data.
A 4-scene library uses about 450 MB of disk.

## Documentation

- [docs/poc-report.md](docs/poc-report.md): proof-of-concept results, benchmarks, visual assessment, gaps
- [docs/architecture.md](docs/architecture.md): modules, data flow, decisions, dependencies
- [docs/imagery-sources.md](docs/imagery-sources.md): sources, CRS, GSD, masks
- [docs/licensing.md](docs/licensing.md): licences and attribution rules
- [docs/development-plan.md](docs/development-plan.md): milestone checklist and open decisions
- [docs/spec.md](docs/spec.md): the build specification (source of truth for scope)

## Attribution

Output built from the default library must carry: *"Contains modified Copernicus Sentinel data
[year(s)]"*. The exact years are in each manifest's `attribution` field.
