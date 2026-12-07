"""Tile-library catalogue in SQLite (stdlib).

Table and column names follow the spec's entities (imagery_sources, satellite_tiles) so the
catalogue can later be migrated to Postgres/PostGIS. Geometries are stored as WKT (WGS84) plus
SVY21 bounds; paths are stored relative to the library directory and are never exposed
as absolute paths.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS imagery_sources (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    source_name TEXT NOT NULL,
    scene_identifier TEXT NOT NULL,
    acquisition_date TEXT,
    source_gsd_m REAL NOT NULL,
    licence_name TEXT NOT NULL,
    licence_url TEXT NOT NULL,
    usage_constraints TEXT NOT NULL,
    attribution TEXT NOT NULL,
    synthetic INTEGER NOT NULL DEFAULT 0,
    metadata TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS satellite_tiles (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES imagery_sources(id),
    status TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')),
    reject_reason TEXT,
    grid_x INTEGER NOT NULL,
    grid_y INTEGER NOT NULL,
    image_path TEXT,
    preview_path TEXT,
    checksum_sha256 TEXT,
    bounds_wkt TEXT NOT NULL,
    bounds_svy21 TEXT NOT NULL,
    centroid_lon REAL NOT NULL,
    centroid_lat REAL NOT NULL,
    width_px INTEGER NOT NULL,
    height_px INTEGER NOT NULL,
    footprint_w_m REAL NOT NULL,
    footprint_h_m REAL NOT NULL,
    zoom REAL NOT NULL DEFAULT 1,
    rotation_deg REAL NOT NULL DEFAULT 0,
    source_gsd_m REAL NOT NULL,
    mean_luminance REAL,
    contrast REAL,
    texture_score REAL,
    edge_density REAL,
    cloud_score REAL NOT NULL,
    shadow_score REAL NOT NULL,
    near_cloud_ratio REAL NOT NULL,
    water_ratio REAL NOT NULL,
    valid_pixel_ratio REAL NOT NULL,
    coverage_ratio REAL NOT NULL,
    planning_areas TEXT NOT NULL,
    feature_version TEXT,
    metadata TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_tiles_status ON satellite_tiles(status);
CREATE INDEX IF NOT EXISTS ix_tiles_grid ON satellite_tiles(grid_x, grid_y);
CREATE INDEX IF NOT EXISTS ix_tiles_source ON satellite_tiles(source_id);
"""

TILE_COLUMNS = [
    "id",
    "source_id",
    "status",
    "reject_reason",
    "grid_x",
    "grid_y",
    "image_path",
    "preview_path",
    "checksum_sha256",
    "bounds_wkt",
    "bounds_svy21",
    "centroid_lon",
    "centroid_lat",
    "width_px",
    "height_px",
    "footprint_w_m",
    "footprint_h_m",
    "zoom",
    "rotation_deg",
    "source_gsd_m",
    "mean_luminance",
    "contrast",
    "texture_score",
    "edge_density",
    "cloud_score",
    "shadow_score",
    "near_cloud_ratio",
    "water_ratio",
    "valid_pixel_ratio",
    "coverage_ratio",
    "planning_areas",
    "feature_version",
    "metadata",
]


def connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    con.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    return con


def set_meta(con: sqlite3.Connection, key: str, value) -> None:
    con.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )


def get_meta(con: sqlite3.Connection, key: str, default=None):
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def upsert_source(con: sqlite3.Connection, prov: dict) -> str:
    sid = f"{prov['provider']}:{prov['scene_identifier']}"
    con.execute(
        """INSERT OR REPLACE INTO imagery_sources VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            sid,
            prov["provider"],
            prov["source_name"],
            prov["scene_identifier"],
            prov.get("acquisition_date"),
            float(prov["source_gsd_m"]),
            prov["licence_name"],
            prov["licence_url"],
            prov["usage_constraints"],
            prov["attribution"],
            int(bool(prov.get("synthetic"))),
            json.dumps(prov),
        ),
    )
    return sid


def insert_tile(con: sqlite3.Connection, row: dict) -> None:
    values = []
    for col in TILE_COLUMNS:
        v = row.get(col)
        if col in ("bounds_svy21", "planning_areas", "metadata"):
            v = json.dumps(v if v is not None else ({} if col == "metadata" else []))
        values.append(v)
    placeholders = ",".join("?" * len(TILE_COLUMNS))
    con.execute(
        f"INSERT OR REPLACE INTO satellite_tiles ({','.join(TILE_COLUMNS)}) VALUES ({placeholders})",
        values,
    )


def tile_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for col in ("bounds_svy21", "planning_areas", "metadata"):
        d[col] = json.loads(d[col])
    return d


def accepted_tiles(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute(
        "SELECT * FROM satellite_tiles WHERE status = 'accepted' ORDER BY id"
    ).fetchall()
    return [tile_dict(r) for r in rows]


def sources(con: sqlite3.Connection) -> dict[str, dict]:
    rows = con.execute("SELECT * FROM imagery_sources ORDER BY id").fetchall()
    return {r["id"]: {**dict(r), "metadata": json.loads(r["metadata"])} for r in rows}
