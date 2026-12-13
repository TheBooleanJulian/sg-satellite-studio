import json

from PIL import Image

from sg_satellite.gallery import write_gallery


def test_gallery_lists_renders_with_summaries(tmp_path):
    (tmp_path / "anim").mkdir()
    (tmp_path / "anim" / "a&b.mp4").write_bytes(b"\0")
    (tmp_path / "anim" / "a&b.manifest.json").write_text(
        json.dumps(
            {
                "summary": {
                    "frames": 3,
                    "mean_layout_correlation": 0.9,
                    "distinct_tiles": 7,
                    "mean_tile_changes": 1.5,
                }
            }
        )
    )
    Image.new("RGB", (4, 4)).save(tmp_path / "x.png")
    Image.new("RGB", (4, 4)).save(tmp_path / "x.contact-sheet.png")
    page = write_gallery(tmp_path).read_text(encoding="utf-8")
    assert 'src="anim/a&amp;b.mp4"' in page and "3 frames" in page
    assert 'src="x.png"' in page and 'href="x.contact-sheet.png"' in page
    assert 'src="x.contact-sheet.png"' not in page  # linked, not embedded


def test_gallery_summarises_geomosaic_renders(tmp_path):
    (tmp_path / "geo").mkdir()
    (tmp_path / "geo" / "clip.mp4").write_bytes(b"")
    (tmp_path / "geo" / "clip.manifest.json").write_text(
        json.dumps(
            {
                "schema": "sgs-geomosaic-manifest/1",
                "summary": {
                    "frames": 3,
                    "mean_pixel_agreement": 0.91,
                    "mean_tiles": 120,
                    "distinct_windows": 400,
                },
                "frames": [],
            }
        )
    )
    page = write_gallery(tmp_path).read_text(encoding="utf-8")
    assert "pixel agreement 0.91" in page and "400 distinct" in page
