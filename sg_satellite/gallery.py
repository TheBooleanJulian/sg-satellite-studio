"""Local preview page: ``output/index.html`` listing every render, newest first.

A single static HTML file with relative links, so it works opened straight from disk. It is
regenerated on demand and lives in git-ignored ``output/``.
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path

VIDEO = {".mp4", ".webm"}
IMAGE = {".png", ".jpg", ".jpeg", ".webp"}
SKIP_SUFFIXES = (".contact-sheet.png",)  # very large; linked from their render instead

CSS = """
:root{--bg:#05060d;--surface:#0b0e1a;--raised:#121629;--ink:#e8ecff;--muted:#9aa3c7;
--cyan:#00e5ff;--magenta:#ff2bd6}
@media (prefers-color-scheme:light){:root{--bg:#f3f5ff;--surface:#fff;--raised:#eaeefc;
--ink:#0b1030;--muted:#4a5378;--cyan:#007f94;--magenta:#b0128f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 "IBM Plex Sans",system-ui,sans-serif}
header{padding:24px 32px;border-bottom:1px solid var(--raised)}
h1,h2{font-family:"Chakra Petch",system-ui,sans-serif;font-weight:600;margin:0}
h1{font-size:24px}h2{font-size:18px;margin:32px 32px 12px}
.note{color:var(--muted);margin-top:6px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:16px;padding:0 32px}
.card{background:var(--surface);border:1px solid var(--raised);border-radius:8px;overflow:hidden}
.card video,.card img{display:block;width:100%;background:#000}
.meta{padding:10px 12px;font:12px/1.5 "JetBrains Mono",ui-monospace,monospace;color:var(--muted)}
.meta a{color:var(--cyan)}.meta b{color:var(--ink);font-weight:500}
footer{padding:32px;color:var(--muted);font-size:13px}
"""


def _summary(path: Path) -> str:
    stem = path.name.removesuffix(".comparison.mp4").removesuffix(path.suffix)
    m = path.with_name(stem + ".manifest.json")
    if not m.exists():
        return ""
    try:
        data = json.loads(m.read_text())
    except (OSError, ValueError):
        return ""
    s = data.get("summary")
    fr = (data.get("frames") or [{}])[0].get("metrics", {})
    if data.get("schema", "").startswith("sgs-geomosaic"):
        if s:
            return (
                f"geomosaic · {s['frames']} frames · pixel agreement {s['mean_pixel_agreement']} · "
                f"{s['mean_tiles']} windows/frame · {s['distinct_windows']} distinct"
            )
        return (
            f"geomosaic · pixel agreement {fr.get('pixel_agreement')} · {fr.get('tiles')} windows"
        )
    if s:  # animation
        return (
            f"{s['frames']} frames · layout r {s['mean_layout_correlation']} · "
            f"{s['distinct_tiles']} tiles · {s['mean_tile_changes']} tile changes/frame"
        )
    if fr:
        return f"layout r {round(fr.get('layout_correlation') or 0, 3)}"
    return ""


def _card(path: Path, root: Path) -> str:
    rel = path.relative_to(root).as_posix()
    href = html.escape(rel)
    when = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    size = f"{path.stat().st_size / 1e6:.1f} MB"
    if path.suffix.lower() in VIDEO:
        media = f'<video src="{href}" controls preload="metadata" loop></video>'
    else:
        media = f'<a href="{href}"><img src="{href}" loading="lazy" alt=""></a>'
    extra = []
    stem = path.name.removesuffix(path.suffix)
    sheet = path.with_name(stem + ".contact-sheet.png")
    if sheet.exists():
        extra.append(f'<a href="{html.escape(sheet.relative_to(root).as_posix())}">tiles</a>')
    man = path.with_name(stem.removesuffix(".comparison") + ".manifest.json")
    if man.exists():
        extra.append(f'<a href="{html.escape(man.relative_to(root).as_posix())}">manifest</a>')
    summary = html.escape(_summary(path))
    links = " · ".join(extra)
    return (
        f'<div class="card">{media}<div class="meta"><b>{html.escape(rel)}</b><br>'
        f"{when} · {size}{' · ' + summary if summary else ''}"
        f"{'<br>' + links if links else ''}</div></div>"
    )


def write_gallery(root: Path) -> Path:
    files = [
        p
        for p in root.rglob("*")
        if p.is_file()
        and p.suffix.lower() in VIDEO | IMAGE
        and not p.name.endswith(SKIP_SUFFIXES)
        and not p.name.startswith("still_")
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    videos = [p for p in files if p.suffix.lower() in VIDEO]
    images = [p for p in files if p.suffix.lower() in IMAGE]
    sections = []
    for title, group in (("Videos", videos), ("Images", images)):
        if group:
            cards = "".join(_card(p, root) for p in group)
            sections.append(f'<h2>{title}</h2><div class="grid">{cards}</div>')
    page = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>SG Satellite Studio previews</title><style>{CSS}</style></head><body>"
        "<header><h1>SG Satellite Studio previews</h1>"
        f'<div class="note">{len(files)} files in {html.escape(str(root))}. '
        "Local only: renders of third-party animations are not for redistribution.</div></header>"
        + ("".join(sections) or '<p class="note" style="padding:0 32px">No renders yet.</p>')
        + "<footer>Contains modified Copernicus Sentinel data. Regenerate with "
        "<code>python -m sg_satellite.cli gallery</code>.</footer></body></html>"
    )
    out = root / "index.html"
    out.write_text(page, encoding="utf-8")
    return out
