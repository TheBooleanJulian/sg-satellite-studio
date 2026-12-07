"""Singapore coverage boundary from an authoritative, maintained dataset.

Source: URA "Master Plan 2019 Planning Area Boundary (No Sea)" on data.gov.sg, published under
the Singapore Open Data Licence v1.0. Its 55 planning areas include the offshore island planning
areas (Western Islands, Southern Islands, North-Eastern Islands, ...). The coverage boundary is
the union of all planning areas; we do not hand-code an island list.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import shapely
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from . import config, geo
from .net import download, request_json

log = logging.getLogger(__name__)

DATASET_ID = "d_4765db0e87b9c86336792efe8a1f7a66"
DATASET_NAME = "Master Plan 2019 Planning Area Boundary (No Sea)"
PUBLISHER = "Urban Redevelopment Authority (URA), via data.gov.sg"
LICENCE_NAME = "Singapore Open Data Licence v1.0"
LICENCE_URL = "https://data.gov.sg/open-data-licence"
ATTRIBUTION = (
    "Contains information from Master Plan 2019 Planning Area Boundary (No Sea) accessed on "
    "{date} from data.gov.sg, made available under the Singapore Open Data Licence v1.0"
)
FILENAME = "mp2019_planning_area_no_sea.geojson"
POLL_URL = f"https://api-open.data.gov.sg/v1/public/api/datasets/{DATASET_ID}/poll-download"
META_URL = f"https://api-production.data.gov.sg/v2/public/api/datasets/{DATASET_ID}/metadata"


@dataclass(frozen=True)
class PlanningArea:
    name: str
    code: str
    region: str
    geometry: BaseGeometry  # WGS84


def default_path() -> Path:
    return config.boundaries_dir() / FILENAME


def fetch_boundary(dest_dir: Path | None = None) -> Path:
    """Download the boundary GeoJSON and write a provenance sidecar next to it."""
    dest_dir = dest_dir or config.boundaries_dir()
    dest = dest_dir / FILENAME
    url = request_json(POLL_URL)["data"]["url"]
    download(url, dest)
    try:
        meta = request_json(META_URL)["data"]
    except Exception as exc:  # metadata is nice-to-have; the file itself is what matters
        log.warning("could not fetch dataset metadata: %s", exc)
        meta = {}
    retrieved = datetime.now(UTC).isoformat(timespec="seconds")
    provenance = {
        "dataset_id": DATASET_ID,
        "dataset_name": meta.get("name", DATASET_NAME),
        "publisher": PUBLISHER,
        "managed_by": meta.get("managedBy"),
        "dataset_last_updated": meta.get("lastUpdatedAt"),
        "coverage_start": meta.get("coverageStart"),
        "crs": geo.WGS84,
        "licence_name": LICENCE_NAME,
        "licence_url": LICENCE_URL,
        "attribution": ATTRIBUTION.format(date=retrieved[:10]),
        "retrieved_at": retrieved,
        "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
    }
    dest.with_suffix(".provenance.json").write_text(json.dumps(provenance, indent=2))
    log.info("boundary saved to %s", dest)
    return dest


def load_provenance(path: Path) -> dict:
    side = path.with_suffix(".provenance.json")
    return json.loads(side.read_text()) if side.exists() else {"source_file": path.name}


def load_planning_areas(path: Path | None = None) -> list[PlanningArea]:
    path = path or default_path()
    if not path.exists():
        raise FileNotFoundError(
            f"boundary file {path.name} not found; run `python -m sg_satellite.cli fetch-boundary`"
        )
    data = json.loads(path.read_text())
    areas = []
    for feat in data["features"]:
        props = feat.get("properties") or {}
        geom = shapely.make_valid(shapely.force_2d(shape(feat["geometry"])))
        areas.append(
            PlanningArea(
                name=str(props.get("PLN_AREA_N", props.get("name", "UNKNOWN"))),
                code=str(props.get("PLN_AREA_C", "")),
                region=str(props.get("REGION_N", "")),
                geometry=geom,
            )
        )
    areas.sort(key=lambda a: a.name)
    return areas


def coverage_geometry(areas: list[PlanningArea], crs: str = geo.WGS84) -> BaseGeometry:
    """Union of all planning areas, in ``crs``."""
    union = shapely.union_all([a.geometry for a in areas])
    return geo.transform_geom(union, geo.WGS84, crs)


class AreaIndex:
    """Spatial lookup of which planning areas a footprint intersects (SVY21, metric)."""

    def __init__(self, areas: list[PlanningArea]):
        self.names = [a.name for a in areas]
        self.geoms = [geo.transform_geom(a.geometry, geo.WGS84, geo.SVY21) for a in areas]
        self.tree = shapely.STRtree(self.geoms)

    def intersecting(self, footprint_svy21: BaseGeometry) -> list[str]:
        idx = self.tree.query(footprint_svy21, predicate="intersects")
        return sorted(self.names[i] for i in idx)
