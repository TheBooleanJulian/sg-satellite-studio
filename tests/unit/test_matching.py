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
