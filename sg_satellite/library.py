"""Tile generation and tile-library build (spec sections 7-8).

Tiles are cut on a *global* SVY21 grid (multiples of the stride from the SVY21 origin), so the
same footprint lines up across scenes and the cleanest acquisition per location can be chosen.
Footprints are defined in metres; pixel dimensions follow from the source GSD. Display/preview
size is a separate setting and is never confused with source resolution.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import rasterio
import rasterio.features
from PIL import Image
from scipy.ndimage import distance_transform_edt

from . import boundary, catalog, config, features, geo
from .ingestion.base import VALID_CLASSES, Quality
from .prepare import PREPARE_VERSION

log = logging.getLogger(__name__)

TILING_VERSION = "tile-v1"
ID_NAMESPACE = uuid.UUID("5d0a8f3e-6b1c-4f4e-9a57-2b7f0c3e8a11")


@dataclass(frozen=True)
class TilingConfig:
    tile_w_m: float = 480.0
    tile_h_m: float = 270.0
    stride_w_m: float | None = None  # None = tile width (no overlap)
    stride_h_m: float | None = None
    min_valid: float = 0.95  # min fraction of clear/water pixels not near cloud
    min_coverage: float = 0.25  # min fraction of the footprint inside the Singapore boundary
    coverage_buffer_m: float = 0.0  # grow the boundary (e.g. to admit near-shore water)
    cloud_buffer_m: float = 300.0  # pixels this close to cloud/shadow/invalid count as invalid
    per_location: str = "best"  # "best" (one acquisition per footprint) or "all"
    preview_w: int = 160
    preview_h: int = 90

    @property
    def stride(self) -> tuple[float, float]:
        return (self.stride_w_m or self.tile_w_m, self.stride_h_m or self.tile_h_m)


def tile_id(scene_id: str, gx: int, gy: int, cfg: TilingConfig) -> str:
    sw, sh = cfg.stride
    key = f"{scene_id}|{geo.SVY21}|{gx}|{gy}|{cfg.tile_w_m}x{cfg.tile_h_m}|{sw}x{sh}|{PREPARE_VERSION}"
    return str(uuid.uuid5(ID_NAMESPACE, key))


def _grid_range(lo: float, hi: float, size: float, stride: float) -> range:
    first = int(np.ceil(lo / stride - 1e-9))
    last = int(np.floor((hi - size) / stride + 1e-9))
    return range(first, last + 1)


def scan_scene(scene_dir: Path, coverage_svy21, cfg: TilingConfig) -> tuple[list[dict], dict]:
    """Cut one prepared scene into candidate tiles with quality statistics (no files written)."""
    prov = json.loads((scene_dir / "provenance.json").read_text())
    gsd = float(prov["source_gsd_m"])
    sw, sh = cfg.stride
    for v in (cfg.tile_w_m, cfg.tile_h_m, sw, sh):
        if abs(v / gsd - round(v / gsd)) > 1e-6:
            raise ValueError(f"tile size/stride {v} m is not a multiple of the {gsd} m GSD")
    tw, th = round(cfg.tile_w_m / gsd), round(cfg.tile_h_m / gsd)

    with rasterio.open(scene_dir / "image.tif") as src:
        if src.crs.to_string() != geo.SVY21:
            raise ValueError(f"{scene_dir.name}: prepared scene is not in {geo.SVY21}")
        image = src.read()
        T = src.transform
        bounds = src.bounds
    with rasterio.open(scene_dir / "quality.tif") as src:
        quality = src.read(1)

    cov_geom = (
        coverage_svy21.buffer(cfg.coverage_buffer_m) if cfg.coverage_buffer_m else coverage_svy21
    )
    in_cov = rasterio.features.rasterize(
        [(cov_geom, 1)], out_shape=quality.shape, transform=T, fill=0, dtype="uint8"
    ).astype(bool)
    bad = np.isin(quality, [Quality.CLOUD, Quality.SHADOW, Quality.INVALID])
    radius_px = cfg.cloud_buffer_m / gsd
    near_bad = distance_transform_edt(~bad) <= radius_px if radius_px > 0 else bad
    valid = np.isin(quality, VALID_CLASSES) & ~near_bad

    tiles, skipped_outside = [], 0
    for gy in _grid_range(bounds.bottom, bounds.top, cfg.tile_h_m, sh):
        for gx in _grid_range(bounds.left, bounds.right, cfg.tile_w_m, sw):
            x0, y0 = gx * sw, gy * sh
            x1, y1 = x0 + cfg.tile_w_m, y0 + cfg.tile_h_m
            col, row = round((x0 - T.c) / gsd), round((T.f - y1) / gsd)
            win = np.s_[row : row + th, col : col + tw]
            coverage_ratio = float(in_cov[win].mean())
            if coverage_ratio < cfg.min_coverage:
                skipped_outside += 1
                continue
            q = quality[win]
            n = q.size
            stats = {
                "nodata_ratio": float((q == Quality.NODATA).sum() / n),
                "cloud_score": float((q == Quality.CLOUD).sum() / n),
                "shadow_score": float((q == Quality.SHADOW).sum() / n),
                "water_ratio": float((q == Quality.WATER).sum() / n),
                "near_cloud_ratio": float(near_bad[win].mean()),
                "valid_pixel_ratio": float(valid[win].mean()),
                "coverage_ratio": coverage_ratio,
            }
            if stats["nodata_ratio"] > 0:
                reason = "nodata"
            elif stats["valid_pixel_ratio"] < cfg.min_valid:
                reason = "cloud_or_invalid"
            else:
                reason = None
            tiles.append(
                {
                    "scene_dir": scene_dir,
                    "prov": prov,
                    "gx": gx,
                    "gy": gy,
                    "bounds_svy21": [x0, y0, x1, y1],
                    "window": (row, col, th, tw),
                    "rgb": None if reason else image[:, row : row + th, col : col + tw],
                    "reject_reason": reason,
                    **stats,
                }
            )
    summary = {
        "scene_identifier": prov["scene_identifier"],
        "candidates": len(tiles),
        "accepted": sum(t["reject_reason"] is None for t in tiles),
        "skipped_outside_coverage": skipped_outside,
    }
    return tiles, summary


def _rank_key(t: dict):
    # best first: most valid, least cloud, most recent acquisition, then scene id (stable)
    acq = t["prov"].get("acquisition_date") or ""
    return (-t["valid_pixel_ratio"], t["cloud_score"], _desc(acq), t["prov"]["scene_identifier"])


def _desc(s: str) -> tuple:
    return tuple(-ord(c) for c in s)


def build_library(
    name: str,
    scene_dirs: list[Path],
    cfg: TilingConfig,
    *,
    boundary_path: Path | None = None,
    out_root: Path | None = None,
    allow_synthetic: bool = False,
) -> dict:
    """Build (or rebuild) tile library ``name`` from prepared scenes."""
    if not scene_dirs:
        raise ValueError("no prepared scenes given; run `ingest` first")
    out = (out_root or config.libraries_dir()) / name
    if out.exists():
        shutil.rmtree(out)  # rebuilds are idempotent: never leave stale tiles behind
    (out / "tiles").mkdir(parents=True)
    (out / "previews").mkdir()

    bpath = boundary_path or boundary.default_path()
    shutil.copyfile(bpath, out / "boundary.geojson")  # libraries are self-contained
    areas = boundary.load_planning_areas(bpath)
    coverage = boundary.coverage_geometry(areas, geo.SVY21)
    area_index = boundary.AreaIndex(areas)

    provs = [json.loads((d / "provenance.json").read_text()) for d in scene_dirs]
    synthetic = [p for p in provs if p.get("synthetic")]
    if synthetic and len(synthetic) != len(provs) and not allow_synthetic:
        raise ValueError("refusing to mix synthetic fixtures with real imagery in one library")

    candidates, summaries = [], []
    for d in sorted(scene_dirs):
        tiles, summary = scan_scene(d, coverage, cfg)
        candidates.extend(tiles)
        summaries.append(summary)
        log.info("scanned %s: %s", d.name, summary)

    # choose per footprint
    by_loc: dict[tuple[int, int], list[dict]] = {}
    for t in candidates:
        by_loc.setdefault((t["gx"], t["gy"]), []).append(t)
    accepted, rejected = [], []
    for key in sorted(by_loc):
        group = by_loc[key]
        rejected.extend(t for t in group if t["reject_reason"] is not None)
        ok = sorted((t for t in group if t["reject_reason"] is None), key=_rank_key)
        if cfg.per_location == "best":
            accepted.extend(ok[:1])
            for t in ok[1:]:
                t["reject_reason"] = "superseded_by_better_acquisition"
                t["rgb"] = None
                rejected.append(t)
        else:
            accepted.extend(ok)

    con = catalog.connect(out / "catalog.sqlite")
    source_ids = {p["scene_identifier"]: catalog.upsert_source(con, p) for p in provs}
    feat_rows, rgb_rows, ids = [], [], []
    for t in accepted + rejected:
        is_ok = t["reject_reason"] is None
        sid = t["prov"]["scene_identifier"]
        tid = tile_id(sid, t["gx"], t["gy"], cfg)
        x0, y0, x1, y1 = t["bounds_svy21"]
        fp_svy = geo.bounds_polygon(x0, y0, x1, y1)
        fp_84 = geo.transform_geom(fp_svy, geo.SVY21, geo.WGS84)
        cx, cy = geo.transform_points([(x0 + x1) / 2], [(y0 + y1) / 2], geo.SVY21, geo.WGS84)
        row = {
            "id": tid,
            "source_id": source_ids[sid],
            "status": "accepted" if is_ok else "rejected",
            "reject_reason": t["reject_reason"],
            "grid_x": t["gx"],
            "grid_y": t["gy"],
            "bounds_wkt": fp_84.wkt,
            "bounds_svy21": [x0, y0, x1, y1],
            "centroid_lon": float(cx[0]),
            "centroid_lat": float(cy[0]),
            "width_px": t["window"][3],
            "height_px": t["window"][2],
            "footprint_w_m": cfg.tile_w_m,
            "footprint_h_m": cfg.tile_h_m,
            "source_gsd_m": float(t["prov"]["source_gsd_m"]),
            "planning_areas": area_index.intersecting(fp_svy),
            "metadata": {"tiling_version": TILING_VERSION, "window_row_col": t["window"][:2]},
        }
        for k in ("cloud_score", "shadow_score", "near_cloud_ratio", "water_ratio"):
            row[k] = t[k]
        row["valid_pixel_ratio"] = t["valid_pixel_ratio"]
        row["coverage_ratio"] = t["coverage_ratio"]
        if is_ok:
            rgb = np.ascontiguousarray(t["rgb"].transpose(1, 2, 0))
            rel = Path("tiles") / tid[:2] / f"{tid}.png"
            prel = Path("previews") / tid[:2] / f"{tid}.webp"
            (out / rel).parent.mkdir(exist_ok=True)
            (out / prel).parent.mkdir(exist_ok=True)
            Image.fromarray(rgb).save(out / rel, optimize=False)
            Image.fromarray(rgb).resize(
                (cfg.preview_w, cfg.preview_h), Image.Resampling.LANCZOS
            ).save(out / prel, quality=85)
            patch = features.to_patch(features.luma(rgb))
            fv = features.features_from_patches(patch)[0]
            row.update(
                image_path=rel.as_posix(),
                preview_path=prel.as_posix(),
                checksum_sha256=hashlib.sha256((out / rel).read_bytes()).hexdigest(),
                mean_luminance=float(fv[features.SL_MEAN]),
                contrast=float(fv[features.SL_CONTRAST]),
                texture_score=float(fv[features.SL_TEXTURE]),
                edge_density=float(fv[features.SL_EDGE]),
                feature_version=features.FEATURE_VERSION,
            )
            row["metadata"]["pixel_sha256"] = hashlib.sha256(rgb.tobytes()).hexdigest()
            row["metadata"]["preview_note"] = (
                f"preview resized from {rgb.shape[1]}x{rgb.shape[0]} native px for display; "
                f"source GSD unchanged"
            )
            feat_rows.append(fv)
            rgb_rows.append(features.rgb_features(rgb))
            ids.append(tid)
        catalog.insert_tile(con, row)

    order = np.argsort(np.array(ids)) if ids else np.array([], dtype=int)
    ids_sorted = [ids[i] for i in order]
    feats = (
        np.array(feat_rows, dtype=np.float32)[order]
        if ids
        else np.zeros((0, len(features.FEATURE_NAMES)), np.float32)
    )
    rgbs = np.array(rgb_rows, dtype=np.float32)[order] if ids else np.zeros((0, 3), np.float32)
    np.savez(out / "features.npz", ids=np.array(ids_sorted), features=feats, rgb=rgbs)

    checks = con.execute(
        "SELECT id, checksum_sha256 FROM satellite_tiles WHERE status='accepted' ORDER BY id"
    ).fetchall()
    snapshot = hashlib.sha256("\n".join(f"{r[0]}:{r[1]}" for r in checks).encode()).hexdigest()
    reasons: dict[str, int] = {}
    for t in rejected:
        reasons[t["reject_reason"]] = reasons.get(t["reject_reason"], 0) + 1
    info = {
        "name": name,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "tiling_version": TILING_VERSION,
        "feature_version": features.FEATURE_VERSION,
        "feature_names": features.FEATURE_NAMES,
        "feature_docs": features.FEATURE_DOCS,
        "tiling": asdict(cfg),
        "crs": geo.SVY21,
        "boundary": boundary.load_provenance(bpath),
        "scenes": summaries,
        "accepted_tiles": len(ids),
        "rejected_tiles": len(rejected),
        "reject_reasons": reasons,
        "snapshot_sha256": snapshot,
        "synthetic": bool(synthetic),
    }
    catalog.set_meta(con, "library", info)
    con.commit()
    con.close()
    (out / "library.json").write_text(json.dumps(info, indent=2))
    log.info("library %s: %d accepted, %d rejected", name, len(ids), len(rejected))
    return info


@dataclass
class Library:
    """A loaded tile library: feature matrix plus catalogue rows, ordered by tile id."""

    path: Path
    info: dict
    ids: list[str]
    features: np.ndarray
    rgb: np.ndarray
    tiles: list[dict]
    sources: dict[str, dict]

    @classmethod
    def load(cls, name_or_path: str | Path) -> Library:
        p = Path(name_or_path)
        if not (p / "library.json").exists():
            p = config.libraries_dir() / str(name_or_path)
        if not (p / "library.json").exists():
            raise FileNotFoundError(f"tile library {name_or_path!s} not found; run build-library")
        info = json.loads((p / "library.json").read_text())
        npz = np.load(p / "features.npz")
        con = catalog.connect(p / "catalog.sqlite")
        tiles = catalog.accepted_tiles(con)
        srcs = catalog.sources(con)
        con.close()
        ids = [str(i) for i in npz["ids"]]
        if ids != [t["id"] for t in tiles]:
            raise ValueError("features.npz and catalog.sqlite disagree; rebuild the library")
        return cls(p, info, ids, npz["features"], npz["rgb"], tiles, srcs)

    def tile_image(self, i: int) -> Image.Image:
        return Image.open(self.path / self.tiles[i]["image_path"]).convert("RGB")
