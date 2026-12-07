"""Imagery providers. Add a provider by implementing ImageryProvider and registering it here."""

from __future__ import annotations

from .base import ImageryProvider, Quality, Scene, SceneDownload


def get_provider(name: str) -> ImageryProvider:
    if name == "sentinel-2":
        from .sentinel2 import Sentinel2Provider

        return Sentinel2Provider()
    if name == "test-fixture":
        from .fixture import FixtureProvider

        return FixtureProvider()
    raise ValueError(f"unknown provider {name!r}; available: sentinel-2, test-fixture")


__all__ = ["ImageryProvider", "Quality", "Scene", "SceneDownload", "get_provider"]
