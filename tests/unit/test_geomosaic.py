"""Land-cover geomosaic on a synthetic scene: classification, layout, uniqueness, stickiness."""

import numpy as np
import pytest
from affine import Affine
from PIL import Image, ImageDraw

from sg_satellite import geomosaic as G
from sg_satellite.ingestion.base import Quality

SIZE = (160, 120)  # 4:3, like Bad Apple!!
CFG = G.GeoConfig(
    height=120,
    big=2,
    small=4,
    rot_step=90,
    scales=(1.0, 0.5),
    budget=40_000,
    clean_m=20,
    puff_clear_m=50,
    strict_from_m=1e9,
    min_land=0.25,
    topk=30,
)


def _scene(seed: int = 0) -> G.Scene:
    """5 x 5 km: vegetation in the west, built-up in the east, a diagonal urban corridor."""
    n = 500
    yy, xx = np.mgrid[0:n, 0:n]
    urban = (xx > 250) | (np.abs(xx - yy) < 25)
    scl = np.where(urban, 5, 4).astype(np.uint8)
    rng = np.random.default_rng(seed)
    noise = rng.integers(0, 120, (3, n, n))  # textured, so built-up is not read as bare sand
    img = np.where(urban, 90, 40)[None].repeat(3, 0) + np.where(urban, noise, noise // 4)
    img = img.astype(np.uint8)
    q = np.full((n, n), Quality.CLEAR, np.uint8)
    land = np.ones((n, n), np.uint8)
    layers = G.classify(img, scl, q, land, CFG)
    return G.Scene(
        f"SYN{seed}", f"2026-01-0{seed + 1}", img, Affine(10, 0, 0, 0, -10, n * 10), layers
    )


@pytest.fixture(scope="module")
def world():
    scenes = [_scene(0), _scene(1)]
    sets = {}
    for g in (1, CFG.big, CFG.small):  # 1: a whole-frame grid for the quadtree tests
        cell = (SIZE[0] // g, SIZE[1] // g)
        desc = G.desc_size(cell[0])
        metas, descs = [], []
        for si, sc in enumerate(scenes):
            m, d = G.scene_candidates(sc, cell, desc, CFG, CFG.scales_for(g))
            metas.append(np.c_[m, np.full(len(m), si)])
            descs.append(d)
        sets[g] = G.WindowSet(
            g, cell, desc, np.concatenate(metas), np.concatenate(descs, 1).astype(np.float32)
        )
    return scenes, sets


def _frame(x: int) -> Image.Image:
    """Black frame, white from column ``x`` to the right (a vertical silhouette edge)."""
    img = Image.new("RGB", SIZE)
    ImageDraw.Draw(img).rectangle((x, 0, SIZE[0], SIZE[1]), fill=(255, 255, 255))
    return img


def test_output_size_keeps_source_aspect():
    assert G.output_size((480, 360), 1080) == (1440, 1080)
    assert G.output_size((1920, 1080), 1080) == (1920, 1080)


def test_extract_masks_edges_and_colours():
    ft = G.extract(_frame(100), SIZE)
    assert ft.mask[:, 100:].all() and not ft.mask[:, :99].any()
    assert ft.edges[:, 99:101].all() and not ft.edges[:, :90].any()
    assert sorted(ft.colours) == [(0, 0, 0), (255, 255, 255)]


def test_classify_splits_bare_ground_and_strict_cloud_rule():
    n = 120
    rng = np.random.default_rng(0)
    img = np.full((3, n, n), 200, np.uint8)  # bright and smooth: bare
    img[:, :, :50] = rng.integers(0, 255, (3, n, 50))  # textured: urban
    img[:, :, 50:] = np.array([30, 70, 35], np.uint8)[:, None, None]  # forest...
    img[:, 110:, 50:] = 200  # ...with a bare strip at the bottom
    yy, xx = np.mgrid[0:n, 0:n]
    puff = 170 * np.exp(-((xx - 90) ** 2 + (yy - 40) ** 2) / (2 * 4.0**2))  # a small cloud
    img = np.clip(img + puff[None], 0, 255).astype(np.uint8)
    scl = np.where(np.arange(n)[None, :] < 50, 5, 4).repeat(n, 0).astype(np.uint8)
    scl[110:, 50:] = 5
    q = np.full((n, n), Quality.CLEAR, np.uint8)
    lc = G.classify(img, scl, q, np.ones((n, n), np.uint8), CFG)
    assert lc["b"][112:, 60:].mean() > 0.9 and lc["u"][:, :40].mean() > 0.9
    assert lc["allowed"][40, 90] == 1  # the SCL rule does not see the puff...
    assert lc["strict"][40, 90] == 0 and lc["strict"][40, 70] == 1  # ...the strict rule does


def test_neighbours_across_mixed_sizes():
    boxes = [(0, 0, 80, 60), (80, 0, 120, 30), (80, 30, 120, 60), (0, 60, 120, 120)]
    nb = G.neighbours(boxes)
    assert sorted((j, s) for j, s, _, _ in nb[0]) == [(1, "right"), (2, "right"), (3, "bottom")]
    assert (0, "left", "right", (0, 30)) in nb[1]
    assert (3, "bottom", "top", (80, 120)) in nb[2]


def test_matcher_draws_the_edge_with_real_land_cover(world):
    scenes, sets = world
    ft = G.extract(_frame(70), SIZE)
    res = G.GeoMatcher(scenes, sets, CFG, SIZE).step(ft)
    comp = G.GeoCompositor(scenes, sets, CFG, SIZE)
    comp.render(res.cells)
    score = G.agreement(comp.urban, ft.mask)
    assert score["pixel_agreement"] > 0.85, score
    # every pixel is covered by exactly one cell
    cover = np.zeros(SIZE[::-1], int)
    for c in res.cells:
        cover[c.box[1] : c.box[3], c.box[0] : c.box[2]] += 1
    assert (cover == 1).all()


def test_windows_never_overlap_on_the_ground(world):
    scenes, sets = world
    res = G.GeoMatcher(scenes, sets, CFG, SIZE).step(G.extract(_frame(70), SIZE))
    discs = [
        (*sets[c.grid].meta[c.cand, :2], sets[c.grid].radius(c.cand, CFG.gsd)) for c in res.cells
    ]
    for i, (x, y, r) in enumerate(discs):
        for x2, y2, r2 in discs[i + 1 :]:
            assert (x - x2) ** 2 + (y - y2) ** 2 >= (r + r2) ** 2 - 1e-6


def test_sticky_cells_hold_until_the_target_moves(world):
    scenes, sets = world
    m = G.GeoMatcher(scenes, sets, CFG, SIZE)
    first = m.step(G.extract(_frame(70), SIZE))
    assert first.metrics["rematched_cells"] == first.metrics["tiles"]
    before = {c.box: c.cand for c in first.cells}

    same = m.step(G.extract(_frame(70), SIZE))
    assert same.metrics["rematched_cells"] == 0 and same.changed == []
    assert {c.box: c.cand for c in same.cells} == before

    moved = m.step(G.extract(_frame(20), SIZE))
    assert moved.metrics["rematched_cells"] > 0
    # the right half stays white in both frames, so its cells keep their windows
    right = [c for c in moved.cells if c.box[0] >= 80]
    assert right and all(before.get(c.box) == c.cand for c in right)


def test_uniform_layout_without_small_grid(world):
    scenes, sets = world
    cfg = G.GeoConfig(**{**G.config_record(CFG), "small": None, "scales": CFG.scales})
    res = G.GeoMatcher(scenes, {CFG.big: sets[CFG.big]}, cfg, SIZE).step(
        G.extract(_frame(70), SIZE)
    )
    assert res.metrics["tiles"] == 4 and res.metrics["big_tiles"] == 4


def test_cloud_puffs_find_soft_blobs_over_forest_not_paths():
    n = 200
    img = np.zeros((3, n, n), np.float32)
    img[:] = np.array([30, 70, 35])[:, None, None]  # dark forest green
    yy, xx = np.mgrid[0:n, 0:n]
    blob = np.exp(-((xx - 60) ** 2 + (yy - 60) ** 2) / (2 * 6.0**2))
    img += 170 * blob[None]  # soft white puff
    img[:, 150, :] = np.array([200, 170, 120])[:, None]  # 1 px sandy path
    img[:, 120:126, 100:180] = np.array([190, 160, 110])[:, None, None]  # 6 px tan road
    puffs = G.cloud_puffs(np.clip(img, 0, 255).astype(np.uint8))
    assert puffs[55:66, 55:66].mean() > 0.5
    assert not puffs[140:160].any() and not puffs[115:130, 100:180].any()


def test_fresh_mode_never_carries_a_window_or_its_ground_over(world):
    scenes, sets = world
    cfg = G.GeoConfig(**{**G.config_record(CFG), "scales": CFG.scales, "motion": "fresh"})
    m = G.GeoMatcher(scenes, sets, cfg, SIZE)
    ft = G.extract(_frame(70), SIZE)
    prev = m.step(ft)
    for _ in range(3):  # identical frames: every window must still change
        cur = m.step(ft)
        assert cur.metrics["window_changes"] == cur.metrics["tiles"]
        old = [
            (*sets[c.grid].meta[c.cand, :2], sets[c.grid].radius(c.cand, cfg.gsd))
            for c in prev.cells
        ]
        for c in cur.cells:
            x, y = sets[c.grid].meta[c.cand, :2]
            r = sets[c.grid].radius(c.cand, cfg.gsd)
            assert all((x - a) ** 2 + (y - b) ** 2 >= (r + q) ** 2 - 1e-6 for a, b, q in old)
        comp = G.GeoCompositor(scenes, sets, cfg, SIZE)
        comp.render(cur.cells)
        assert G.agreement(comp.urban, ft.mask)["pixel_agreement"] > 0.75  # still draws the edge
        prev = cur


def test_dark_green_water_reads_as_black_and_bright_blue_water_does_not():
    n = 60
    img = np.zeros((3, n, n), np.uint8)
    img[:, :, :30] = np.array([25, 60, 35], np.uint8)[:, None, None]  # dark, green: a reservoir
    img[:, :, 30:] = np.array([70, 140, 190], np.uint8)[:, None, None]  # bright blue: open sea
    scl = np.full((n, n), 6, np.uint8)
    q = np.full((n, n), Quality.CLEAR, np.uint8)
    lc = G.classify(img, scl, q, np.ones((n, n), np.uint8), CFG)
    assert lc["d"][:, :25].all() and not lc["d"][:, 35:].any()
    assert lc["w"][:, 35:].all()
    # cost for black is the "neither" share: small for dark water, full for bright water
    assert lc["o"][:, :25].max() <= 0.2 and lc["o"][:, 35:].min() == 1


def _cfg(**kw):
    return G.GeoConfig(**{**G.config_record(CFG), "scales": CFG.scales, **kw})


def test_quadtree_keeps_a_uniform_frame_whole_and_splits_at_edges(world):
    scenes, sets = world
    cfg = _cfg(coarse=(1,))
    black = G.extract(Image.new("RGB", SIZE), SIZE)
    res = G.GeoMatcher(scenes, sets, cfg, SIZE).step(black)
    assert res.metrics["tiles"] == 1 and res.cells[0].grid == 1  # one window for the frame
    comp = G.GeoCompositor(scenes, sets, cfg, SIZE)
    comp.render(res.cells)
    assert G.agreement(comp.urban, black.mask)["pixel_agreement"] > 0.95
    edge = G.extract(_frame(70), SIZE)
    res = G.GeoMatcher(scenes, sets, cfg, SIZE).step(edge)
    assert res.metrics["tiles"] > 1 and min(c.grid for c in res.cells) >= 2
    comp.render(res.cells)
    assert G.agreement(comp.urban, edge.mask)["pixel_agreement"] > 0.85


def test_big_tiles_split_rather_than_show_a_poor_window(world):
    scenes, sets = world
    black = G.extract(Image.new("RGB", SIZE), SIZE)
    for cap, slack in ((0.10, 0.03), (-1.0, -1.0)):  # the default, and "no big window fits"
        cfg = _cfg(coarse=(1,), motion="hop", big_max_cost=cap, big_slack=slack)
        m = G.GeoMatcher(scenes, sets, cfg, SIZE)
        finest = m.levels[-1]
        last: set = set()
        for _ in range(6):  # a still black stretch
            res = m.step(black)
            now = {(c.box, c.grid, c.cand) for c in res.cells}
            assert not now & last  # splitting never re-shows last frame's window in a cell
            last = now
            for c in res.cells:
                if c.grid != finest:
                    best = float(m.costs[(c.grid, m.boxes[c.grid].index(c.box))][1][0])
                    assert c.cost <= max(cap, best + slack) + 1e-6
        if cap < 0:  # every big tile split down to the finest grid
            assert {c.grid for c in res.cells} == {finest}
            assert res.metrics["tiles"] == len(m.boxes[finest])


def test_big_tiles_never_hide_a_chunk_of_silhouette_at_their_edge(world):
    """A white patch filling one corner block: the whole-frame tile's mean cost is low, but it
    would leave a chunk of the patch out. The block rule makes the frame split instead."""
    scenes, sets = world
    img = Image.new("RGB", SIZE)
    ImageDraw.Draw(img).rectangle((0, 0, 40, 30), fill=(255, 255, 255))
    ft = G.extract(img, SIZE)
    drawn = {}
    for block_max in (None, 0.15):
        cfg = _cfg(coarse=(1,), motion="hop", block_grid=4, block_max=block_max)
        m = G.GeoMatcher(scenes, sets, cfg, SIZE)
        for _ in range(4):
            res = m.step(ft)
            if block_max is not None:  # every big tile's window fits block by block
                for c in res.cells:
                    if c.grid < 4:
                        key = (c.grid, m.boxes[c.grid].index(c.box))
                        assert m._block_ok(key, np.array([c.cand]), m.costs[key][2])[0]
        comp = G.GeoCompositor(scenes, sets, cfg, SIZE)
        comp.render(res.cells)
        drawn[block_max] = (min(c.grid for c in res.cells), comp.urban[:30, :40].mean())
    assert drawn[None][0] == 1 and drawn[None][1] < 0.9  # the old rule hid part of the patch
    assert drawn[0.15][0] > 1 and drawn[0.15][1] > 0.95


def test_block_rule_judges_this_frames_target_not_the_cached_one(world):
    """Candidate lists are refreshed only when a target moves more than ``sticky`` on average;
    a patch creeping into one block moves less than that. Big tiles must still fit this frame."""
    scenes, sets = world
    m = G.GeoMatcher(scenes, sets, _cfg(coarse=(1,), motion="hop", block_grid=4), SIZE)
    for w in range(0, 48, 3):
        img = Image.new("RGB", SIZE)
        if w:
            ImageDraw.Draw(img).rectangle((0, 0, w, 30), fill=(255, 255, 255))
        for c in m.step(G.extract(img, SIZE)).cells:
            if c.grid < 4:
                key = (c.grid, m.boxes[c.grid].index(c.box))
                assert m._block_ok(key, np.array([c.cand]), m._now(key))[0], (w, c.grid)


def test_patch_rematches_only_failing_frames_and_joins_without_carry_over(world):
    scenes, sets = world
    corner = Image.new("RGB", SIZE)
    ImageDraw.Draw(corner).rectangle((0, 0, 40, 30), fill=(255, 255, 255))
    black = Image.new("RGB", SIZE)
    seq = [black] * 3 + [corner] * 3 + [black] * 3  # whole-frame tiles, then the patch
    fts = [G.extract(img, SIZE) for img in seq]
    before = G.GeoMatcher(scenes, sets, _cfg(coarse=(1,), motion="hop", block_max=None), SIZE)
    old = [before.step(ft).cells for ft in fts]  # rendered before the block rule
    cfg = _cfg(coarse=(1,), motion="hop", block_grid=4)
    made = []

    def make():
        made.append(G.GeoMatcher(scenes, sets, cfg, SIZE))
        return made[-1]

    new, stats = G.patch_runs(make, lambda k: fts[k], old)
    assert stats["failed"] == 3 and {3, 4, 5} <= set(new)
    final = [new[k][0] if k in new else old[k] for k in range(9)]
    assert all(k in new for k in range(9) if G._fails_blocks(made[0], old[k], fts[k]))
    assert not any(G._fails_blocks(made[0], final[k], fts[k]) for k in range(9))
    assert 0 not in new  # frames before the first failure stay as they were
    for a, b in zip(final[:-1], final[1:], strict=True):  # no carry-over, at both joins too
        assert not {(c.box, c.grid, c.cand) for c in a} & {(c.box, c.grid, c.cand) for c in b}
    made.clear()
    again, _ = G.patch_runs(make, lambda k: fts[k], old, done=new)  # resume: nothing to redo
    assert len(made) == 1 and again.keys() == new.keys()


def test_hop_changes_every_cell_rarely_repeats_recent_windows_and_reuses_neighbours(world):
    scenes, sets = world
    cfg = _cfg(motion="hop", hop_memory=4)
    m = G.GeoMatcher(scenes, sets, cfg, SIZE)
    ft = G.extract(_frame(70), SIZE)
    shown: dict = {}
    last: dict = {}
    hopped = recent = cells = 0
    for _ in range(8):  # a still frame: the case that used to flicker or freeze
        res = m.step(ft)
        now = {c.box: c.cand for c in res.cells}
        cells += len(now)
        for box, cand in now.items():
            recent += cand in shown.get(box, [])[-4:]  # a window from its last 4 frames
            shown.setdefault(box, []).append(cand)
        if last:
            assert all(last.get(b) != c for b, c in now.items())  # every cell changes
            grid = {c.box: c.grid for c in res.cells}
            hopped += sum(
                1 for b, c in now.items() if c in {w for b2, w in last.items() if b2 != b and
                                                     grid.get(b2) == grid[b]}
            )  # fmt: skip
        last = now
        comp = G.GeoCompositor(scenes, sets, cfg, SIZE)
        comp.render(res.cells)
        assert G.agreement(comp.urban, ft.mask)["pixel_agreement"] > 0.8  # still draws the edge
    assert hopped > 0  # some windows moved to a neighbouring cell
    assert recent < 0.1 * cells  # recent windows only when good ones run short


def test_candidate_lists_hold_one_window_per_place(world):
    scenes, sets = world
    m = G.GeoMatcher(scenes, sets, _cfg(topk=10, topk_pool=200), SIZE)
    t, e, _ = G.grid_targets(G.extract(_frame(70), SIZE), CFG.small, sets[CFG.small].desc)
    idx, val = m._costs(CFG.small, t, e)
    spots = m._spots(CFG.small)
    for row, v in zip(idx, val, strict=True):
        assert len(set(spots[row].tolist())) == len(row)  # ten different places
        assert (np.diff(v) >= 0).all()  # best first


# -- monitor ---------------------------------------------------------------------------------------
def _areas():
    """Two synthetic planning areas over the synthetic scene (west and east halves)."""
    import shapely

    from sg_satellite import geo
    from sg_satellite.boundary import PlanningArea

    def area(name, x0, x1):
        g = geo.transform_geom(shapely.box(x0, 0, x1, 5000), geo.SVY21, geo.WGS84)
        return PlanningArea(name, name[:2], "TEST REGION", g)

    return [area("FOREST WEST", 0, 2500), area("TOWN EAST", 2500, 5000)]


def test_place_namer_names_points_and_offshore():
    from sg_satellite.monitor import PlaceNamer

    namer = PlaceNamer(_areas())
    assert namer.lookup(1000, 2000) == ("Forest West", "Test Region")
    assert namer.name(4000, 100) == "Town East"
    assert namer.name(6000, 2500) == "Off Town East"


def test_labels_only_touch_tile_corners():
    from sg_satellite.monitor import label_tiles

    frame = np.full((120, 160, 3), 40, np.uint8)
    out = np.asarray(label_tiles(frame, [((0, 0, 160, 120), "Serangoon")]))
    changed = np.argwhere((out != frame).any(-1))
    assert len(changed) and changed[:, 0].max() < 20 and changed[:, 1].max() < 80


def test_monitor_frame_has_panel_and_featured_window(world):
    import shapely

    from sg_satellite.monitor import FrameInfo, Monitor, PlaceNamer, panel_width

    scenes, sets = world
    for sc in scenes:
        sc.info.update(platform="sentinel-2x", scene_cloud_pct=1.5)
    ft = G.extract(_frame(70), SIZE)
    res = G.GeoMatcher(scenes, sets, CFG, SIZE).step(ft)
    comp = G.GeoCompositor(scenes, sets, CFG, SIZE)
    img = comp.render(res.cells, cover=True)
    metrics = {**res.metrics, **G.agreement(comp.urban, ft.mask), "carried_over": 0}
    mon = Monitor(scenes, sets, CFG, PlaceNamer(_areas()), shapely.box(0, 0, 5000, 5000))
    fi = FrameInfo(
        7, 100, 233, ft.canvas, ft.mask, comp.urban, res.cells, metrics, len(res.cells), comp.cover
    )
    out = mon.compose(img, fi)
    assert out.size == (SIZE[0] + panel_width(SIZE[1]), SIZE[1])  # panel scaled to fit
    assert len(mon.recent) == 1  # the featured place is remembered
    # featured = a big window the silhouette's edge runs through, not a uniform one
    area = [(c.box[2] - c.box[0]) * (c.box[3] - c.box[1]) for c in res.cells]
    big = [i for i, a in enumerate(area) if a == max(area)]
    pick = big[-1]
    urban = np.zeros_like(comp.urban)
    x0, y0, x1, y1 = res.cells[pick].box
    urban[y0:y1, x0 : (x0 + x1) // 2] = True
    fi.urban, fi.mask, fi.cover = urban, urban.astype(np.float32), None
    assert mon.featured(fi) == pick
    assert mon.heat.sum() == len(res.cells)  # every window lands on the map


def test_replay_rebuilds_cells_from_segment_manifests(world, tmp_path):
    import json

    import pytest

    scenes, sets = world
    matcher = G.GeoMatcher(scenes, sets, CFG, SIZE)
    steps = [matcher.step(G.extract(_frame(x), SIZE)) for x in (60, 70, 80)]
    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    (frames_dir / "frames.json").write_text(
        json.dumps({"frames": [{"frame": n} for n in range(10, 20)]})
    )
    paths = []
    for seg, (first, chunk) in enumerate(((12, steps[:2]), (14, steps[2:]))):
        table = G._WindowTable(scenes, sets, CFG)
        frames = [
            {"frame": first + k, "cells": [[*c.box, table.ref(c)] for c in r.cells],
             "metrics": {"tiles": len(r.cells), "pixel_agreement": 0.5}}
            for k, r in enumerate(chunk)
        ]  # fmt: skip
        paths.append(tmp_path / f"seg{seg}.json")
        paths[-1].write_text(json.dumps({"windows": table.rows, "frames": frames}))
    saved: dict = {}
    assert G._load_replay(paths, frames_dir, saved) == (2, 3)  # index of frame 12, 3 frames
    for n, step in zip((12, 13, 14), steps, strict=True):
        cells, metrics = saved[n]
        assert [(c.box, c.grid, c.cand) for c in cells] == [
            (c.box, c.grid, c.cand) for c in step.cells
        ]
        assert metrics == {"tiles": len(step.cells)}  # agreement is recomputed on replay
    late = json.loads(paths[1].read_text())
    late["frames"][0]["frame"] = 16  # frames 14 and 15 missing
    paths[1].write_text(json.dumps(late))
    with pytest.raises(ValueError, match="gap"):
        G._load_replay(paths, frames_dir, {})
