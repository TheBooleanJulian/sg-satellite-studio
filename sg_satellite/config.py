"""Paths and environment settings. Reads environment variables only (no .env parser dependency)."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

STAC_URL = os.environ.get("SGS_STAC_URL") or "https://earth-search.aws.element84.com/v1"
STAC_COLLECTION = os.environ.get("SGS_STAC_COLLECTION") or "sentinel-2-c1-l2a"


def data_dir() -> Path:
    return Path(os.environ.get("SGS_DATA_DIR") or REPO_ROOT / "data")


def boundaries_dir() -> Path:
    return data_dir() / "boundaries"


def source_dir() -> Path:
    """Raw provider downloads (AOI windows in the provider's native CRS)."""
    return data_dir() / "source"


def scenes_dir() -> Path:
    """Prepared scenes: reprojected to SVY21, with a generic quality mask."""
    return data_dir() / "processed" / "scenes"


def libraries_dir() -> Path:
    return data_dir() / "processed" / "libraries"
