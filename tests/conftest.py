"""Shared fixtures. Everything here is synthetic and labelled as such; no real imagery is used."""

from __future__ import annotations

from pathlib import Path

import pytest

from sg_satellite.ingestion.fixture import FixtureProvider, write_fixture_boundary
from sg_satellite.library import TilingConfig, build_library
from sg_satellite.prepare import prepare_scene


@pytest.fixture
def data_dir(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("SGS_DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


@pytest.fixture
def fixture_library(data_dir):
    """A tiny synthetic tile library built through the real pipeline (prepare -> tile)."""
    boundary_path = write_fixture_boundary(data_dir / "boundaries" / "fixture.geojson")
    prov = FixtureProvider()
    raw = data_dir / "source" / "test-fixture" / "FIXTURE_7"
    prov.download_scene("FIXTURE_7", raw)
    scene = data_dir / "processed" / "scenes" / "FIXTURE_7"
    prepare_scene(raw, scene)
    cfg = TilingConfig(tile_w_m=480, tile_h_m=270, cloud_buffer_m=50, min_coverage=0.25)
    info = build_library("fixture", [scene], cfg, boundary_path=boundary_path)
    return data_dir / "processed" / "libraries" / "fixture", info
