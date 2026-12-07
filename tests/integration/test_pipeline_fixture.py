"""End-to-end on the synthetic fixture: prepare -> tile -> features -> match -> compose -> manifest."""

import csv
import json
import sqlite3

import numpy as np
import pytest
from PIL import Image

from sg_satellite import matching
from sg_satellite.library import Library, TilingConfig, build_library
from sg_satellite.pipeline import mosaic_image
from sg_satellite.targets import silhouette_card


def test_library_build_records_quality_and_provenance(fixture_library):
    path, info = fixture_library
    assert info["synthetic"] is True
    assert info["accepted_tiles"] > 16
    assert info["reject_reasons"].get("cloud_or_invalid", 0) > 0  # the fixture's cloud patch
    con = sqlite3.connect(path / "catalog.sqlite")
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM satellite_tiles").fetchall()
    for r in rows:
        assert r["bounds_wkt"].startswith("POLYGON")
        assert r["source_gsd_m"] == 10.0 and r["footprint_w_m"] == 480
        if r["status"] == "accepted":
            assert r["valid_pixel_ratio"] >= 0.95 and r["checksum_sha256"]
            assert (path / r["image_path"]).exists() and (path / r["preview_path"]).exists()
            assert json.loads(r["planning_areas"])  # derived by spatial intersection
            assert r["width_px"] == 48 and r["height_px"] == 27
    src = con.execute("SELECT * FROM imagery_sources").fetchone()
    assert "NOT SATELLITE IMAGERY" in src["source_name"] and src["synthetic"] == 1


def test_rebuild_is_idempotent_and_ids_are_stable(fixture_library, data_dir):
    path, info = fixture_library
    ids1 = Library.load(path).ids
    scene = data_dir / "processed" / "scenes" / "FIXTURE_7"
    cfg = TilingConfig(tile_w_m=480, tile_h_m=270, cloud_buffer_m=50)
    info2 = build_library(
        "fixture", [scene], cfg, boundary_path=data_dir / "boundaries" / "fixture.geojson"
    )
    assert Library.load(path).ids == ids1
    assert info2["snapshot_sha256"] == info["snapshot_sha256"]


def test_tile_size_must_respect_gsd(data_dir, fixture_library):
    scene = data_dir / "processed" / "scenes" / "FIXTURE_7"
    with pytest.raises(ValueError, match="multiple"):
        build_library(
            "bad",
            [scene],
            TilingConfig(tile_w_m=485, tile_h_m=270),
            boundary_path=data_dir / "boundaries" / "fixture.geojson",
        )


def test_single_frame_mosaic_end_to_end(fixture_library, tmp_path):
    path, _ = fixture_library
    lib = Library.load(path)
    target = tmp_path / "card.png"
    silhouette_card((320, 240)).save(target)
    out = tmp_path / "out" / "mosaic.png"
    m = mosaic_image(lib, target, out, grid_cr=(4, 4), size=(640, 360))
    assert Image.open(out).size == (640, 360)
    cells = m["frames"][0]["cells"]
    assert len(cells) == 16
    assert len({c["tile_id"] for c in cells}) == 16  # no duplicates within a frame
    assert {(c["cell_x"], c["cell_y"]) for c in cells} == {
        (x, y) for x in range(4) for y in range(4)
    }
    tiles = {t["id"]: t for t in lib.tiles}
    for c in cells:  # every cell traceable to a catalogued tile with a footprint and source
        t = tiles[c["tile_id"]]
        assert c["bounds_wkt"] == t["bounds_wkt"] and c["scene_identifier"] == "FIXTURE_7"
    assert m["library"]["synthetic"] is True
    assert m["sources"][0]["licence_name"]
    with open(out.with_name("mosaic.assignments.csv"), newline="") as fh:
        assert len(list(csv.DictReader(fh))) == 16
    assert out.with_name("mosaic.contact-sheet.png").exists()
    assert json.loads(out.with_name("mosaic.manifest.json").read_text())["schema"].startswith(
        "sgs-"
    )


def test_mosaic_reproducible(fixture_library, tmp_path):
    lib = Library.load(fixture_library[0])
    target = tmp_path / "card.png"
    silhouette_card((320, 240)).save(target)
    runs = [
        mosaic_image(
            lib, target, tmp_path / f"m{i}.png", grid_cr=(4, 4), size=(640, 360), write_extras=False
        )
        for i in range(2)
    ]
    assert runs[0]["frames"][0]["assignment_sha256"] == runs[1]["frames"][0]["assignment_sha256"]
    assert runs[0]["output"]["pixels_sha256"] == runs[1]["output"]["pixels_sha256"]


def test_grid_larger_than_library_fails_clearly(fixture_library, tmp_path):
    lib = Library.load(fixture_library[0])
    target = tmp_path / "card.png"
    silhouette_card((320, 240)).save(target)
    with pytest.raises(matching.InsufficientTilesError):
        mosaic_image(lib, target, tmp_path / "x.png", grid_cr=(30, 30), size=(600, 300))
    allow = matching.MatchConfig(duplicates="allow")
    m = mosaic_image(
        lib,
        target,
        tmp_path / "y.png",
        grid_cr=(30, 30),
        size=(600, 300),
        cfg=allow,
        write_extras=False,
    )
    assert len(m["frames"][0]["cells"]) == 900


def test_refuses_to_mix_synthetic_and_real(fixture_library, data_dir):
    import shutil

    scene = data_dir / "processed" / "scenes" / "FIXTURE_7"
    fake_real = scene.parent / "REAL_LOOKING"
    shutil.copytree(scene, fake_real)
    prov = json.loads((fake_real / "provenance.json").read_text())
    prov.pop("synthetic")
    (fake_real / "provenance.json").write_text(json.dumps(prov))
    with pytest.raises(ValueError, match="synthetic"):
        build_library(
            "mixed",
            [scene, fake_real],
            TilingConfig(tile_w_m=480, tile_h_m=270),
            boundary_path=data_dir / "boundaries" / "fixture.geojson",
        )


def test_cloud_patch_tiles_are_rejected(fixture_library):
    path, _ = fixture_library
    con = sqlite3.connect(path / "catalog.sqlite")
    # the fixture puts cloud in the top-left sixth; tiles there must be rejected
    rows = con.execute(
        "SELECT status, cloud_score FROM satellite_tiles WHERE cloud_score > 0"
    ).fetchall()
    assert rows and all(s == "rejected" for s, _ in rows)
    assert np.isfinite([c for _, c in rows]).all()
