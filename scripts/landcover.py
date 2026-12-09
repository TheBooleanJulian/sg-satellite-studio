"""Approximate land-cover class per tile, for evaluation only (not used in matching).

Heuristic on the tile's own pixels and quality mask: water if the SCL water share > 50%,
vegetation if green dominates the mean colour, bare/sand if bright and smooth, else built-up.
It is a rough diagnostic, not a land-use map.
"""

from __future__ import annotations

import numpy as np

from sg_satellite import features as F


def landcover(lib) -> np.ndarray:
    f, rgb = lib.features, lib.rgb
    water = np.array([t["water_ratio"] > 0.5 for t in lib.tiles])
    veg = (rgb[:, 1] > rgb[:, 0]) & (rgb[:, 1] > rgb[:, 2])
    bare = (f[:, F.SL_MEAN] > 0.5) & (f[:, F.SL_EDGE] < 0.25)
    out = np.full(len(lib.ids), "built-up", dtype=object)
    out[bare] = "bare/sand"
    out[veg] = "vegetation"
    out[water] = "water"
    return out
