import numpy as np
import pytest
from PIL import Image

from sg_satellite.composition import Grid, _crop_to_aspect, cell_patches, fit_to_canvas, parse_pair


@pytest.mark.parametrize(
    "cols,rows,w,h", [(12, 12, 1920, 1080), (12, 7, 1920, 1080), (7, 5, 100, 61)]
)
def test_grid_boxes_tile_canvas_exactly(cols, rows, w, h):
    boxes = Grid(cols, rows, w, h).boxes()
    assert len(boxes) == cols * rows
    cover = np.zeros((h, w), int)
    for x0, y0, x1, y1 in boxes:
        cover[y0:y1, x0:x1] += 1
    assert (cover == 1).all()


def test_fit_modes_make_the_transformation_explicit():
    img = Image.new("RGB", (400, 300), (255, 255, 255))  # 4:3, like Bad Apple
    padded = np.asarray(fit_to_canvas(img, (1600, 900), "pad"))
    assert padded.shape == (900, 1600, 3)
    assert padded[:, :200].max() == 0 and padded[:, 200:1400].min() == 255  # pillarbox bars
    cropped = np.asarray(fit_to_canvas(img, (1600, 900), "crop"))
    assert cropped.min() == 255
    with pytest.raises(ValueError):
        fit_to_canvas(img, (10, 10), "zoom")


def test_cell_patches_follow_target_luminance():
    img = Image.new("RGB", (160, 90), (0, 0, 0))
    img.paste((255, 255, 255), (80, 0, 160, 90))
    p = cell_patches(img, Grid(2, 1, 160, 90))
    assert p[0].mean() == pytest.approx(0) and p[1].mean() == pytest.approx(1)


def test_crop_to_aspect_and_parse_pair():
    assert _crop_to_aspect(Image.new("RGB", (100, 100)), 16 / 9).size == (100, 56)
    assert parse_pair("32x18") == (32, 18)
