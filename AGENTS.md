# AGENTS.md: sg-satellite-studio

Repository rules for AI agents. The global TheBooleanJulian `AGENTS.md` still applies; this file
adds project specifics.

- **Scope source of truth:** `docs/spec.md`. Milestone status: `docs/development-plan.md`.
- **Real imagery only:** never present synthetic or placeholder pixels as satellite imagery.
  Test fixtures must stay labelled (`synthetic: true`) and cannot be mixed into real libraries.
- **Provenance:** every tile keeps source, scene id, acquisition date, GSD, footprint and licence.
  Never infer location from filenames. Never describe resized pixels as higher resolution than
  10 m.
- **Engine independence:** `sg_satellite/matching.py`, `features.py` and `composition.py` must not
  import API, UI or CLI code.
- **Determinism:** no unseeded randomness. If you change features, matching or tiling, bump
  `FEATURE_VERSION`, `ALGORITHM_VERSION` or `TILING_VERSION` respectively.
- **Do not commit** imagery, tiles, frames, renders, `data/` or `output/`. Only small, attributed
  report images may go in `docs/poc/`.
- **Source animations** (for example Bad Apple!!) are third-party copyrighted media. Fetch them
  only when the user asks (`fetch-video`). They stay in git-ignored `data/`; never commit their
  frames or renders.
- **Run before committing:** `python -m pytest` and `ruff check . && ruff format --check .`
- **Python 3.12**, dependencies pinned in `requirements*.txt`, each justified in `docs/architecture.md`.
- **Git:** `feature/*` → `dev` → PR → `main`. Conventional Commits.
- **Working copy:** keep the clone outside synced folders such as Google Drive; their file locks
  break git.
