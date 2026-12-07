import numpy as np
import pytest

from sg_satellite import features as F


def test_luma_extremes():
    assert F.luma(np.array([[255, 255, 255]], np.uint8))[0] == pytest.approx(1.0)
    assert F.luma(np.array([[0, 0, 0]], np.uint8))[0] == 0.0
    assert F.luma(np.array([[0, 255, 0]], np.uint8))[0] == pytest.approx(0.7152)


def test_flat_patch_features():
    f = F.features_from_patches(np.full((18, 32), 0.4, np.float32))[0]
    assert f[F.SL_MEAN] == pytest.approx(0.4)
    assert (
        f[F.SL_CONTRAST] == pytest.approx(0, abs=1e-6)
        and f[F.SL_EDGE] == 0
        and f[F.SL_TEXTURE] == pytest.approx(0, abs=1e-6)
    )
    assert np.allclose(f[F.SL_LAYOUT], 0.4)
    assert f[F.SL_HIST].sum() == pytest.approx(1.0)
    assert f[F.SL_HIST][3] == pytest.approx(1.0)  # 0.4 * 8 = 3.2 -> bin 3


def test_half_black_half_white_layout_and_edges():
    p = np.zeros((18, 32), np.float32)
    p[:, 16:] = 1.0
    f = F.features_from_patches(p)[0]
    assert f[F.SL_MEAN] == pytest.approx(0.5)
    assert f[F.SL_CONTRAST] == pytest.approx(1.0)
    layout = f[F.SL_LAYOUT].reshape(3, 4)
    assert np.allclose(layout[:, :2], 0) and np.allclose(layout[:, 2:], 1)
    assert 0 < f[F.SL_EDGE] < 0.2  # only the boundary columns are edges


def test_all_features_in_unit_range_and_batch_consistent():
    rng = np.random.default_rng(0)
    batch = rng.random((10, 18, 32)).astype(np.float32)
    feats = F.features_from_patches(batch)
    assert feats.shape == (10, len(F.FEATURE_NAMES))
    assert feats.min() >= 0 and feats.max() <= 1
    assert np.allclose(feats[3], F.features_from_patches(batch[3])[0])


def test_to_patch_is_area_average():
    lum = np.zeros((54, 96), np.float32)
    lum[:27] = 1.0
    patch = F.to_patch(lum)
    assert patch.shape == (18, 32)
    assert patch[:9].mean() == pytest.approx(1.0) and patch[9:].mean() == pytest.approx(0.0)
