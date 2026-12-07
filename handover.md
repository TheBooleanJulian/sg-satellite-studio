# Handover

State on 2026-12-07: Milestones 0–2 are complete on branch `feature/m0-m2-poc` (local only, not
pushed). Start with [docs/poc-report.md](docs/poc-report.md).

## Julian's next steps
- [ ] Look over the PoC images in [docs/poc/](docs/poc/) and confirm the result is convincing enough to continue
- [ ] Decide on the GitHub repo name and visibility so the branch can be pushed and a `repos.toml` entry added ([development-plan.md, open decision 5](docs/development-plan.md))
- [ ] Decide hosted storage: Supabase + R2 rather than the spec's PostGIS + Redis + R2 ([open decision 1](docs/development-plan.md))
- [ ] Place your own copy of the Bad Apple!! video locally (for example `data/source/animations/bad-apple.mp4`, which is git-ignored) for Milestone 3

## Reproduce locally
```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/Scripts/python.exe -r requirements-dev.txt
.venv/Scripts/python.exe -m sg_satellite.cli ingest --max-scenes 4 --max-cloud 15
.venv/Scripts/python.exe -m sg_satellite.cli build-library
.venv/Scripts/python.exe -m sg_satellite.cli mosaic --input tests/fixtures/targets/silhouette_card.png --output output/poc/card.png
```
