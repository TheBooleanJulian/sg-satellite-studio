# Architecture

## Shape today (Milestones 0–2)

The project is a Python engine package, `sg_satellite`, with a CLI front end. The spec's `engine/` maps to this
package; `apps/web`, `services/api` and `services/worker` do not exist yet (Milestones 4–6).

```
ingest:   provider (STAC + COG window) -> data/source/<provider>/<scene>/ {image,scl,quality}.tif + provenance.json
prepare:  reproject to SVY21 @ native GSD  -> data/processed/scenes/<scene>/ {image,quality}.tif
library:  global SVY21 tile grid -> quality stats -> best acquisition per footprint
          -> tiles/*.png (native px), previews/*.webp, features.npz, catalog.sqlite, library.json
mosaic:   target -> fit (pad/crop/stretch) -> grid cells -> luma patches -> luminance mapping
          -> cost matrix -> global assignment (LSA) -> composition -> manifest JSON/CSV
```

| Module | Responsibility |
|---|---|
| `ingestion/base.py` | `ImageryProvider` interface, generic `Quality` classes, provenance validation |
| `ingestion/sentinel2.py` | Earth Search STAC search, COG window reads, SCL → quality mapping, provenance |
| `ingestion/fixture.py` | Synthetic test provider (labelled NOT satellite imagery) |
| `boundary.py` | URA planning-area boundary download, coverage union, planning-area spatial index |
| `geo.py` | CRS constants (EPSG:4326, EPSG:3414) and transforms |
| `prepare.py` | Reprojection to SVY21 and quality-mask alignment |
| `library.py` | Tiling, quality filtering, per-location selection, feature extraction, `Library` loader |
| `features.py` | Luma features shared by tiles and target cells (`lum-v1`) |
| `matching.py` | Cost model, candidate retrieval, global assignment, reuse/temporal terms (`match-v1`) |
| `composition.py` | Target framing, grid geometry, compositing, contact sheets |
| `manifest.py` | Manifest JSON/CSV |
| `video.py` | yt-dlp fetch (optional tool), ffprobe, FFmpeg frame extraction with timestamps |
| `coverage.py`, `benchmark.py`, `targets.py`, `pipeline.py`, `cli.py` | Inspection, measurement, synthetic targets, orchestration, CLI |

Provider-specific code stays in `ingestion/<provider>.py`. Everything after `prepare` is
provider-agnostic.

## Key decisions

1. **Local projected CRS: SVY21 / Singapore TM (EPSG:3414).** This is the Singapore Land Authority's
   projected system, the one OneMap uses. Prepared scenes are resampled once (bilinear for RGB,
   nearest for the mask) from UTM 48N onto a 10 m SVY21 grid. The GSD never changes; source CRS and
   transform are kept in provenance.
2. **Global tile grid.** Tiles sit at multiples of the stride from the SVY21 origin, so the same
   footprint lines up across scenes. For each footprint the cleanest acquisition is kept (most valid
   pixels, then least cloud, then newest date, then scene id). Different dates are never blended
   inside one tile.
3. **Footprints are in metres; display size is separate.** The default footprint is 480×270 m
   (48×27 px at 10 m). At 32×32 on a 1920×1080 frame, cells are 60×34 px, so tiles are upscaled
   about 1.25× for display only. GSD stays 10 m in every record.
4. **Zoom and rotation variants (`tile-v2`).** `--zooms` and `--rotations` add variants of each
   footprint. A zoom of z covers (480/z × 270/z) m; rotation turns the footprint counter-clockwise on
   the ground. Every variant is sampled from the SVY21 scene along its true footprint: bilinear for
   RGB, nearest for masks, with quality and coverage measured on the same samples. Output size is
   always the native pixel count of the footprint at 10 m, so zoomed-in tiles are never upscaled in
   storage. The base variant (zoom 1, 0°) remains an exact pixel window and keeps its tile id. Each
   (variant, footprint) independently gets its cleanest acquisition. The catalogue stores `zoom`,
   `rotation_deg`, the rotated footprint polygon and `metadata.sampling`.
5. **Cloud handling.** The Sentinel-2 SCL is a per-pixel mask at 20 m native resolution. It misses
   many cloud shadows, so pixels within 300 m of any cloud, shadow or invalid pixel also count as
   invalid. A tile needs at least 95% valid pixels. Rejected tiles are still recorded with a reason.
6. **Luminance mapping.** Satellite tiles span about 0.14–0.79 luma (2nd–98th percentile). Target luma
   0..1 is mapped linearly onto that range before matching, so black reads as the darkest real
   ground and white as the brightest. Pixel brightness correction is a separate setting, off by
   default (`--lum-correction`, capped at ±0.15).
7. **Assignment.** By default SciPy `linear_sum_assignment` runs over the whole library, giving
   optimal unique tiles per frame. An optional top-K pool (`--candidates`) exists for larger
   libraries. At the current size, a top-40 pool measurably hurt quality; see the PoC report.
8. **Determinism.** There is no randomness. Ties break by tile index, which is ordered by tile id.
   Tile ids are UUIDv5 of scene, grid cell, footprint, stride and prepare version. Manifests record
   algorithm, feature, tiling and prepare versions, weights, library snapshot hash, target hashes
   and an assignment hash.
9. **Storage: SQLite (stdlib) for now.** The tables mirror the spec's `imagery_sources` and
   `satellite_tiles` entities. Geometry is WKT (WGS84) plus SVY21 bounds. This is an interim choice;
   see "Open decisions" in the development plan.

## Dependencies

| Package | Why the standard library is not enough |
|---|---|
| numpy | vectorised feature and cost computation |
| scipy | `linear_sum_assignment` (global assignment), `distance_transform_edt` (cloud buffer) |
| pillow | image I/O, resizing, compositing |
| rasterio | GeoTIFF/COG windowed reads over HTTP, reprojection, rasterisation (bundles GDAL in its wheel; no system GDAL needed) |
| shapely | boundary geometry, intersections, spatial index |
| pyproj | CRS transforms (EPSG:4326 ↔ EPSG:3414) |

Optional external tool: **yt-dlp**, used only by `fetch-video` to download a URL. It is not in
`requirements.txt`: install it yourself, or pass a local file to `extract-frames`. FFmpeg and
ffprobe are required for video.

Dev only: pytest and ruff (lint and format). No type checker is configured yet; that is an open
decision. GeoPandas, OpenCV and requests are not needed so far.
