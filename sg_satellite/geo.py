"""Coordinate reference systems and geometry transforms.

* WGS84 (EPSG:4326) for interchange and map display.
* SVY21 / Singapore TM (EPSG:3414) for metric work. It is the projected CRS that the Singapore
  Land Authority publishes and OneMap uses for its X/Y coordinates; see docs/imagery-sources.md.
* Rasters keep their source CRS in provenance; prepared scenes are reprojected to SVY21.

Never compute distances or areas in degrees: transform to SVY21 first.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry.base import BaseGeometry

WGS84 = "EPSG:4326"
SVY21 = "EPSG:3414"


@lru_cache(maxsize=32)
def transformer(src: str, dst: str) -> Transformer:
    return Transformer.from_crs(src, dst, always_xy=True)


def transform_points(x, y, src: str, dst: str) -> tuple[np.ndarray, np.ndarray]:
    xs, ys = transformer(src, dst).transform(np.asarray(x, float), np.asarray(y, float))
    return np.asarray(xs), np.asarray(ys)


def transform_geom(geom: BaseGeometry, src: str, dst: str) -> BaseGeometry:
    if src == dst:
        return geom
    tr = transformer(src, dst)

    def _fn(coords: np.ndarray) -> np.ndarray:
        xs, ys = tr.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([xs, ys])

    return shapely.transform(geom, _fn)


def bounds_polygon(minx: float, miny: float, maxx: float, maxy: float) -> BaseGeometry:
    return shapely.box(minx, miny, maxx, maxy)
