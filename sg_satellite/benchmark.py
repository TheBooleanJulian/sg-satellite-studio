"""Performance benchmarks (spec section 18). Measured on whatever machine runs them; no targets."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import time
from pathlib import Path

import numpy as np

from . import features as F
from . import matching
from .composition import Grid, TileCache, cell_patches, compose, fit_to_canvas
from .library import Library
from .targets import moving_silhouette_frames, silhouette_card


def _peak_rss_mb() -> float | None:
    if os.name != "nt":
        try:
            import resource

            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        except Exception:
            return None

    class PMC(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)] + [
            (n, ctypes.c_size_t)
            for n in [
                "PeakWorkingSetSize",
                "WorkingSetSize",
                "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage",
                "PagefileUsage",
                "PeakPagefileUsage",
            ]
        ]

    try:
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.c_void_p(k32.GetCurrentProcess()), ctypes.byref(pmc), pmc.cb
        )
        if not ok:
            return None
        return pmc.PeakWorkingSetSize / 1e6
    except Exception:
        return None


def _t(fn, repeat: int = 5):
    times = []
    out = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t0)
    return float(np.median(times)), out


def run_benchmark(library_name: str, output: Path, grid_cr=(32, 32), size=(1920, 1080)) -> dict:
    lib = Library.load(library_name)
    grid = Grid(grid_cr[0], grid_cr[1], *size)
    cfg = matching.MatchConfig()
    report: dict = {
        "machine": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
        },
        "library": {"name": lib.info["name"], "tiles": len(lib.ids)},
        "grid": [grid.cols, grid.rows],
        "size": list(size),
    }

    # 1. tile feature extraction throughput (decode PNG + luma + patch + features)
    n = min(500, len(lib.ids))
    t0 = time.perf_counter()
    for i in range(n):
        F.features_from_patches(F.to_patch(F.luma(np.asarray(lib.tile_image(i)))))
    dt = time.perf_counter() - t0
    report["feature_extraction_tiles_per_s"] = round(n / dt, 1)

    canvas = fit_to_canvas(silhouette_card(), size, "pad")
    patches = cell_patches(canvas, grid)
    lum_range = matching.luminance_range(lib.features, cfg.mapping_percentiles)
    pen = matching.tile_quality_penalty(lib.tiles, cfg.weights)
    tf = F.features_from_patches(matching.map_luminance(patches, *lum_range))

    # 2. candidate retrieval latency (cost matrix + top-K)
    def retrieval():
        c = matching.cost_matrix(tf, lib.features, cfg.weights, tile_penalty=pen)
        return c, matching.retrieve_candidates(c, 40)

    t_ret, (cost, cand) = _t(retrieval)
    report["cost_matrix_plus_top40_retrieval_ms"] = round(t_ret * 1000, 2)

    # 3. assignment: global (LSA) vs greedy-unique baseline
    t_lsa, idx_lsa = _t(lambda: matching.assign(cost, None, "forbid"), repeat=3)
    t_k40, idx_k40 = _t(lambda: matching.assign(cost, cand, "forbid"), repeat=3)
    t_greedy, idx_g = _t(lambda: matching.assign_greedy_unique(cost))
    rows = np.arange(len(idx_lsa))
    report["assignment"] = {
        "global_lsa_ms": round(t_lsa * 1000, 2),
        "global_top40_union_ms": round(t_k40 * 1000, 2),
        "global_top40_union_total_cost": round(float(cost[rows, idx_k40].sum()), 4),
        "greedy_unique_ms": round(t_greedy * 1000, 2),
        "global_total_cost": round(float(cost[rows, idx_lsa].sum()), 4),
        "greedy_total_cost": round(float(cost[rows, idx_g].sum()), 4),
        "global_layout_correlation": matching.frame_metrics(
            tf, lib.features[idx_lsa], cost[rows, idx_lsa]
        )["layout_correlation"],
        "greedy_layout_correlation": matching.frame_metrics(
            tf, lib.features[idx_g], cost[rows, idx_g]
        )["layout_correlation"],
    }

    # 4. composition time per frame (cold = decoding tiles, warm = cached)
    cache = TileCache(lib)
    t0 = time.perf_counter()
    compose(cache, idx_lsa, grid)
    report["compose_cold_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    t_warm, _ = _t(lambda: compose(cache, idx_lsa, grid), repeat=3)
    report["compose_warm_ms"] = round(t_warm * 1000, 1)

    # 5. 100-frame run: target features + match (+reuse/temporal) + compose, no encode
    w = matching.MatchWeights(reuse=0.02, temporal=0.02)
    cfg100 = matching.MatchConfig(weights=w)
    usage = np.zeros(len(lib.ids))
    prev = None
    stages = {"target_s": 0.0, "match_s": 0.0, "compose_s": 0.0}
    t_all = time.perf_counter()
    for frame in moving_silhouette_frames(100):
        t0 = time.perf_counter()
        p = cell_patches(fit_to_canvas(frame, size, "pad"), grid)
        stages["target_s"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        m = matching.match_frame(
            p,
            lib.features,
            cfg100,
            lum_range=lum_range,
            base_penalty=pen,
            usage=usage,
            previous=prev,
            ctx=lib.context(),
        )
        np.add.at(usage, m.tile_idx, 1)
        prev = m.tile_idx
        stages["match_s"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        compose(cache, m.tile_idx, grid)
        stages["compose_s"] += time.perf_counter() - t0
    report["render_100_frames"] = {
        "total_s": round(time.perf_counter() - t_all, 2),
        **{k: round(v, 2) for k, v in stages.items()},
        "distinct_tiles_used": int((usage > 0).sum()),
        "max_uses_of_one_tile": int(usage.max()),
        "note": "excludes video decode and encode; synthetic moving-silhouette target",
    }
    report["peak_memory_mb"] = _peak_rss_mb()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2))
    return report
