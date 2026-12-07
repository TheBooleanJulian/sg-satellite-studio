"""Sweep grid size x render mode x library on a target image and write a labelled comparison.

Usage: python scripts/evaluate_grids.py --target tests/fixtures/targets/silhouette_card.png \
           --libraries sg-s2 sg-s2-480 --grids 12x12 24x24 32x32 48x48 --out output/poc/eval
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sg_satellite import matching  # noqa: E402
from sg_satellite.composition import parse_pair  # noqa: E402
from sg_satellite.library import Library  # noqa: E402
from sg_satellite.pipeline import mosaic_image  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--libraries", nargs="+", default=["sg-s2"])
    ap.add_argument("--grids", nargs="+", default=["12x12", "24x24", "32x32", "48x48"])
    ap.add_argument("--modes", nargs="+", default=["colour", "grayscale"])
    ap.add_argument("--lum-correction", type=float, default=0.0)
    ap.add_argument("--out", default="output/poc/eval")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows, results = [], []
    for lib_name in a.libraries:
        lib = Library.load(lib_name)
        for g in a.grids:
            cr = parse_pair(g)
            if cr[0] * cr[1] > len(lib.ids):
                results.append(
                    {"library": lib_name, "grid": g, "skipped": "library smaller than grid"}
                )
                continue
            row = []
            for mode in a.modes:
                path = out / f"{lib_name}_{g}_{mode}.png"
                m = mosaic_image(
                    lib,
                    Path(a.target),
                    path,
                    grid_cr=cr,
                    cfg=matching.MatchConfig(),
                    render_mode=mode,
                    lum_correction=a.lum_correction,
                    write_extras=False,
                )
                fr = m["frames"][0]
                results.append(
                    {
                        "library": lib_name,
                        "grid": g,
                        "mode": mode,
                        **fr["metrics"],
                        "match_s": m["timings_s"]["match_s"],
                    }
                )
                row.append(
                    (
                        f"{lib_name} {g} {mode}  layout r={fr['metrics']['layout_correlation']:.3f}",
                        path,
                    )
                )
            rows.append(row)
    thumb = (640, 360)
    sheet = Image.new("RGB", (thumb[0] * len(a.modes), (thumb[1] + 22) * len(rows)), (5, 6, 13))
    d = ImageDraw.Draw(sheet)
    for r, row in enumerate(rows):
        for c, (label, path) in enumerate(row):
            x, y = c * thumb[0], r * (thumb[1] + 22)
            sheet.paste(Image.open(path).resize(thumb, Image.Resampling.LANCZOS), (x, y + 22))
            d.text((x + 6, y + 5), label, fill=(0, 229, 255))
    sheet.save(out / "comparison-sheet.png")
    (out / "results.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
