# Handover

State on 2026-12-07: Milestones 0–2 are done, plus tile zoom/rotation variants and video frame
extraction. Start with [docs/poc-report.md](docs/poc-report.md).

## Julian's next steps
- [ ] Review the PoC images in [docs/poc/](docs/poc/)
- [ ] Decide hosted storage: Supabase + R2 rather than the spec's PostGIS + Redis + R2 ([open decision 1](docs/development-plan.md))
- [ ] Decide whether the default library should include rotation/zoom variants (see the trade-offs in the PoC report)

## Reproduce locally
```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/Scripts/python.exe -r requirements-dev.txt
.venv/Scripts/python.exe -m sg_satellite.cli ingest --max-scenes 4 --max-cloud 15
.venv/Scripts/python.exe -m sg_satellite.cli build-library
.venv/Scripts/python.exe -m sg_satellite.cli fetch-video --url "https://youtu.be/FtutLA63Cp8" --name bad-apple
.venv/Scripts/python.exe -m sg_satellite.cli extract-frames --name bad-apple
```
