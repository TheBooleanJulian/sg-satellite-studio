"""Provider-adapter interface (spec section 7).

Provider-specific code lives in its own module and only has to produce, for an area of interest:

* an RGB image GeoTIFF (uint8, 3 bands, nodata 0) in the provider's native CRS, and
* optionally a quality-mask GeoTIFF (uint8) using the generic :class:`Quality` classes below,
* plus a provenance record (source, scene id, acquisition date, native GSD, licence).

Everything downstream (reprojection, clipping, tiling, features, matching) is provider-agnostic.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path

from shapely.geometry.base import BaseGeometry


class Quality(IntEnum):
    """Generic per-pixel quality classes every provider maps its own mask onto."""

    NODATA = 0
    CLEAR = 1  # valid land / built-up / vegetation
    WATER = 2  # valid, but recorded separately
    CLOUD = 3  # cloud of any probability, including thin cirrus
    SHADOW = 4  # cloud shadow
    INVALID = 5  # saturated / defective / other unusable


VALID_CLASSES = (Quality.CLEAR, Quality.WATER)


@dataclass(frozen=True)
class Scene:
    scene_id: str
    provider: str
    acquired: str  # ISO-8601 acquisition datetime (UTC) as reported by the provider
    scene_cloud_cover: float | None  # scene-level %, NOT a pixel mask
    native_crs: str
    properties: dict = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class SceneDownload:
    scene_id: str
    image_path: Path
    quality_path: Path | None
    provenance: dict


class ImageryProvider(ABC):
    name: str = "abstract"

    @abstractmethod
    def search_scenes(
        self,
        coverage: BaseGeometry,
        date_range: tuple[str, str],
        cloud_cover_max: float,
        limit: int = 100,
    ) -> list[Scene]:
        """Scenes intersecting ``coverage`` (WGS84), best (least cloudy) first."""

    @abstractmethod
    def download_scene(
        self, scene_id: str, destination: Path, coverage: BaseGeometry
    ) -> SceneDownload:
        """Fetch the assets for the part of the scene covering ``coverage`` (WGS84)."""

    @abstractmethod
    def get_provenance(self, scene_id: str) -> dict:
        """Source, identifiers, acquisition date, GSD and licence for ``scene_id``.

        Required keys: provider, source_name, scene_identifier, acquisition_date,
        source_gsd_m, licence_name, licence_url, usage_constraints, attribution.
        """


REQUIRED_PROVENANCE_KEYS = (
    "provider",
    "source_name",
    "scene_identifier",
    "acquisition_date",
    "source_gsd_m",
    "licence_name",
    "licence_url",
    "usage_constraints",
    "attribution",
)


def validate_provenance(prov: dict) -> None:
    missing = [k for k in REQUIRED_PROVENANCE_KEYS if prov.get(k) in (None, "")]
    if missing:
        raise ValueError(f"provenance is missing required keys: {missing}")
