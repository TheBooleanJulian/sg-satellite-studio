import itertools

import numpy as np
import pytest

from sg_satellite import features as F
from sg_satellite import matching as M


def _flat_feats(values):
    return F.features_from_patches(np.stack([np.full((18, 32), v, np.float32) for v in values]))


def test_luminance_distance_dominates_cost():
    target = _flat_feats([0.2])
    tiles = _flat_feats([0.2, 0.5, 0.9])
    cost = M.cost_matrix(target, tiles, M.MatchWeights())
    assert np.argmin(cost[0]) == 0
    assert cost[0, 0] == pytest.approx(0.0, abs=1e-6)
    assert cost[0, 1] < cost[0, 2]


def test_tile_penalty_is_added():
    cost = M.cost_matrix(
        _flat_feats([0.5]),
        _flat_feats([0.5, 0.5]),
        M.MatchWeights(),
        tile_penalty=np.array([0.3, 0.0]),
    )
    assert np.argmin(cost[0]) == 1


def test_candidate_retrieval_breaks_ties_by_index():
    cost = np.array([[0.5, 0.1, 0.1, 0.1, 0.9]])
    assert M.retrieve_candidates(cost, 3).tolist() == [[1, 2, 3]]


def test_forbid_policy_never_repeats_a_tile():
    rng = np.random.default_rng(1)
    cost = rng.random((30, 40))
    cost[:, 7] = 0.0  # one tile that every cell would love
    idx = M.assign(cost, M.retrieve_candidates(cost, 5), "forbid")
    assert len(set(idx.tolist())) == 30


def test_allow_policy_takes_best_per_cell():
    cost = np.array([[0.1, 0.5], [0.1, 0.5]])
    assert M.assign(cost, M.retrieve_candidates(cost, 2), "allow").tolist() == [0, 0]


def test_global_assignment_is_optimal_against_brute_force():
    rng = np.random.default_rng(2)
    for _ in range(20):
        cost = rng.random((5, 6))
        idx = M.assign(cost, M.retrieve_candidates(cost, 6), "forbid")
        best = min(
            sum(cost[i, p[i]] for i in range(5)) for p in itertools.permutations(range(6), 5)
        )
        assert cost[np.arange(5), idx].sum() == pytest.approx(best)


def test_global_assignment_beats_or_equals_greedy():
    rng = np.random.default_rng(3)
    cost = rng.random((50, 80))
    g = M.assign_greedy_unique(cost)
    o = M.assign(cost, M.retrieve_candidates(cost, 80), "forbid")
    r = np.arange(50)
    assert cost[r, o].sum() <= cost[r, g].sum() + 1e-12


def test_small_candidate_union_is_topped_up():
    cost = np.tile(np.arange(10, dtype=float), (6, 1))  # every cell prefers the same tiles
    idx = M.assign(cost, M.retrieve_candidates(cost, 1), "forbid")
    assert sorted(idx.tolist()) == [0, 1, 2, 3, 4, 5]


def test_insufficient_tiles_raises_clear_error():
    with pytest.raises(M.InsufficientTilesError, match="duplicates='allow'"):
        M.assign(np.zeros((5, 3)), np.zeros((5, 3), int), "forbid")


def test_temporal_bonus_keeps_previous_tile_on_near_tie():
    lib = _flat_feats([0.50, 0.51])
    patches = np.full((1, 18, 32), 0.505, np.float32)
    cfg = M.MatchConfig(weights=M.MatchWeights(temporal=0.05), luminance_mapping="none")
    m = M.match_frame(patches, lib, cfg, previous=np.array([1]))
    assert m.tile_idx.tolist() == [1]


def test_reuse_penalty_moves_choice_to_unused_tile():
    lib = _flat_feats([0.50, 0.52])
    patches = np.full((1, 18, 32), 0.50, np.float32)
    cfg = M.MatchConfig(weights=M.MatchWeights(reuse=0.1), luminance_mapping="none")
    assert M.match_frame(patches, lib, cfg).tile_idx.tolist() == [0]
    assert M.match_frame(patches, lib, cfg, usage=np.array([5.0, 0.0])).tile_idx.tolist() == [1]


def test_luminance_mapping_onto_library_range():
    lib = _flat_feats(np.linspace(0.2, 0.6, 50))
    lo, hi = M.luminance_range(lib, (0, 100))
    assert (lo, hi) == pytest.approx((0.2, 0.6))
    assert M.map_luminance(np.array([0.0, 1.0]), lo, hi) == pytest.approx([0.2, 0.6])


def test_match_frame_is_deterministic():
    rng = np.random.default_rng(4)
    lib = F.features_from_patches(rng.random((200, 18, 32)).astype(np.float32))
    patches = rng.random((36, 18, 32)).astype(np.float32)
    ids = [f"t{i:03d}" for i in range(200)]
    a = M.match_frame(patches, lib, M.MatchConfig())
    b = M.match_frame(patches, lib, M.MatchConfig())
    assert a.assignment_hash(ids) == b.assignment_hash(ids)
    assert np.array_equal(a.cost, b.cost)


# -- match-v2: exact pruning, location uniqueness, exclusions ------------------------------
def test_pruned_assignment_equals_full_assignment():
    from scipy.optimize import linear_sum_assignment

    rng = np.random.default_rng(3)
    for _ in range(5):
        cost = rng.random((12, 400))
        cost[:, :30] *= 0.2  # crowd the cheap tiles so the rows compete for them
        idx = M._lsa(cost)
        rows, cols = linear_sum_assignment(cost)
        assert len(set(idx.tolist())) == 12
        assert cost[np.arange(12), idx].sum() == pytest.approx(cost[rows, cols].sum())


def test_group_reduce_takes_cheapest_variant_lowest_index_on_ties():
    cost = np.array([[5.0, 1.0, 1.0, 3.0], [0.5, 2.0, 9.0, 9.0]])
    groups = np.array([0, 1, 1, 0])
    gmin, best = M.group_reduce(cost, groups)
    assert gmin.tolist() == [[3.0, 1.0], [0.5, 2.0]]
    assert best.tolist() == [[3, 1], [0, 1]]


def test_location_uniqueness_uses_each_place_once():
    rng = np.random.default_rng(0)
    cost = rng.random((6, 40))
    groups = np.repeat(np.arange(10), 4)  # 10 places x 4 rotations
    cfg = M.MatchConfig(unique_by="location")
    idx = M.solve(cost, cfg, groups=groups)
    assert len(set(groups[idx].tolist())) == 6
    for c, t in enumerate(idx):  # within its place, each cell got the cheapest variant
        same = np.flatnonzero(groups == groups[t])
        assert cost[c, t] == cost[c, same].min()
    by_tile = M.solve(cost, M.MatchConfig())
    assert cost[np.arange(6), by_tile].sum() <= cost[np.arange(6), idx].sum()


def test_location_uniqueness_needs_groups():
    with pytest.raises(ValueError, match="location groups"):
        M.solve(np.zeros((2, 4)), M.MatchConfig(unique_by="location"))


def test_excluded_tiles_are_never_chosen():
    cost = np.array([[0.0, 1.0, 2.0], [0.0, 1.0, 2.0]])
    excluded = np.array([True, False, False])
    assert sorted(M.solve(cost, M.MatchConfig(), excluded=excluded).tolist()) == [1, 2]


def test_threaded_cost_matrix_matches_single_thread():
    rng = np.random.default_rng(1)
    a, b = rng.random((300, F.SL_HIST.stop)), rng.random((50, F.SL_HIST.stop))
    w = M.MatchWeights()
    np.testing.assert_array_equal(
        M.cost_matrix(a, b, w, workers=1), M.cost_matrix(a, b, w, workers=4)
    )
    pair = M.pair_cost(a[:50], b, w)
    np.testing.assert_allclose(pair, np.diag(M.cost_matrix(a[:50], b, w)), rtol=1e-6)


def test_correlation_is_none_for_a_flat_frame():
    flat = np.full(50, 0.14, dtype=np.float32) + np.float32(1e-8) * np.arange(50)
    assert M._corr(flat, np.linspace(0, 1, 50)) is None


# -- match-v3: water term and spread penalty -------------------------------------------------
def _ctx(centres, groups, water=None):
    centres = np.asarray(centres, dtype=float)
    return M.TileContext(
        water=np.zeros(len(centres)) if water is None else np.asarray(water, dtype=float),
        centres=centres,
        groups=np.asarray(groups),
        areas=np.zeros(len(centres), dtype=int),
    )


def test_crowding_counts_neighbours_and_same_place():
    ctx = _ctx([[0, 0], [100, 0], [5000, 0], [0, 0]], [0, 1, 2, 0])
    crowd = M.crowding(np.array([0]), ctx, radius=500, same_place=10)
    assert crowd.tolist() == [11.0, 1.0, 0.0, 11.0]
    own = M._self_crowding(np.array([0]), ctx, radius=500, same_place=10)
    assert (crowd - own[0]).tolist() == [0.0, 0.0, 0.0, 0.0]  # a cell does not crowd itself


def test_spread_moves_cells_away_from_a_cluster():
    # 4 cells, 8 tiles: tiles 0-3 are cheapest but sit in one spot; 4-7 are spread out.
    centres = [[0, 0], [10, 0], [20, 0], [30, 0], [0, 9000], [9000, 0], [9000, 9000], [-9000, 0]]
    ctx = _ctx(centres, range(8))
    cost = np.tile(np.array([0.0, 0.0, 0.0, 0.0, 0.01, 0.01, 0.01, 0.01]), (4, 1))
    plain = M.spread_solve(cost, M.MatchConfig(weights=M.MatchWeights(spread=0)), ctx)
    spread = M.spread_solve(cost, M.MatchConfig(weights=M.MatchWeights(spread=0.01)), ctx)
    radius = M.MatchConfig().spread_radius_m
    assert M.spread_metrics(plain, ctx, radius)["mean_neighbours_within_radius"] == 3
    assert M.spread_metrics(spread, ctx, radius)["mean_neighbours_within_radius"] < 3
    assert (
        spread.tolist()
        == M.spread_solve(  # deterministic
            cost, M.MatchConfig(weights=M.MatchWeights(spread=0.01)), ctx
        ).tolist()
    )


def test_fixed_tiles_crowd_their_neighbourhood():
    ctx = _ctx([[0, 0], [10, 0], [9000, 0]], [0, 1, 2])
    cost = np.array([[0.0, 0.0, 0.005]])
    cfg = M.MatchConfig(weights=M.MatchWeights(spread=0.01))
    excluded = np.array([True, False, False])
    assert M.spread_solve(cost, cfg, ctx, excluded=excluded).tolist() == [1]
    held = M.spread_solve(cost, cfg, ctx, fixed=np.array([0]), excluded=excluded)
    assert held.tolist() == [2]  # tile 1 sits next to the held tile 0


def test_water_term_keeps_water_out_of_light_cells():
    ctx = _ctx([[0, 0], [9000, 0]], [0, 1], water=[1.0, 0.0])
    w = M.MatchWeights()
    bright = np.array([1.0, 0.0])
    wc = M.water_cost(bright, ctx, w)
    assert wc[0].tolist() == [w.water, 0.0] and wc[1].tolist() == [0.0, 0.0]
    assert M.water_cost(bright, None, w) is None
