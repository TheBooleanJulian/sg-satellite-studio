# Imagery and geographic data sources

## Satellite imagery: Copernicus Sentinel-2 (provider `sentinel-2`)

| Item | Value |
|---|---|
| Catalogue | Element 84 Earth Search STAC v1, `https://earth-search.aws.element84.com/v1` (anonymous) |
| Collection | `sentinel-2-c1-l2a`: Sentinel-2 Collection 1, Level-2A (surface reflectance) |
| Image asset | `visual` (TCI true colour, uint8 RGB from B04/B03/B02). **Native 10 m.** |
| Mask asset | `scl` (Scene Classification Layer). **Native 20 m**, nearest-resampled onto the 10 m grid for indexing only. |
| Hosting | Public AWS S3 cloud-optimised GeoTIFFs. Only the Singapore window is read, about 48 MB per scene. |
| Granule | All of Singapore falls inside MGRS tile **48NUG** (native CRS EPSG:32648, UTM 48N) |
| Selection | Scene-level `eo:cloud_cover` ≤ 15–20%, least cloudy first. This is a whole-granule figure, never treated as a mask. |

The scenes in the current `sg-s2` library, with tiles contributed after per-footprint selection:

| Scene | Acquired (UTC) | Scene cloud % | Tiles |
|---|---|---|---|
| S2C_T48NUG_20260325T033123_L2A | 2026-03-25 | 10.5 | 5,490 |
| S2C_T48NUG_20251205T033614_L2A | 2025-12-05 | 10.7 | 580 |
| S2A_T48NUG_20230927T033258_L2A | 2023-09-27 | 10.7 | 81 |
| S2B_T48NUG_20230316T032720_L2A | 2023-03-16 | 8.5 | 37 |

**Resolution honesty:** 10 m is the native GSD of the TCI bands. Nothing is described as higher
resolution than that. Display previews and mosaic cells are resized for presentation only, and
the manifests keep `source_gsd_m = 10`.

**SCL → quality mapping:** 0 → nodata; 1, 11 → invalid; 2, 4, 5, 7 → clear; 3 → shadow;
6 → water (valid); 8, 9, 10 → cloud. Undefined codes → invalid.

**Known limitations:**
- SCL under-detects cloud shadows over water. The 300 m buffer around detected cloud mitigates
  this but does not remove it entirely.
- Thin haze over bright sand at Tuas and Changi sometimes passes the filter.
- Equatorial cloud cover means no single date is clear everywhere. The library mixes four dates,
  but each tile comes from exactly one scene.

## Coverage boundary: URA Master Plan 2019 Planning Area Boundary (No Sea)

| Item | Value |
|---|---|
| Publisher | Urban Redevelopment Authority, via data.gov.sg, dataset `d_4765db0e87b9c86336792efe8a1f7a66` |
| Content | 55 planning areas, including Western Islands (Jurong Island and others), Southern Islands (Sentosa and others) and North-Eastern Islands (Pulau Ubin, Pulau Tekong) |
| CRS | WGS84 (EPSG:4326) |
| Licence | Singapore Open Data Licence v1.0 |
| Use | The coverage boundary is the union of all planning areas. Tile ↔ planning-area links come from spatial intersection; a tile can belong to several areas. |

The provenance sidecar (`*.provenance.json`) records retrieval date, dataset update date and the
sha256 of the file. Each library copies the exact boundary file it used.

## Coordinate systems

- **EPSG:4326 (WGS84)** for interchange, manifests and maps.
- **EPSG:3414 (SVY21 / Singapore TM)** for all metric work: tiling, areas, distances. The SLA
  definition is Transverse Mercator, origin 1°22′N 103°50′E, false easting 28001.642 m, false
  northing 38744.572 m, scale 1.0, WGS84 ellipsoid. pyproj's EPSG:3414 matches this, and
  `tests/unit/test_geo_boundary.py` checks it.

## Not used

- **OneMap** is a reference and basemap service, not imagery. It is not used for tiles.
- **NUS 2023 Singapore satellite mosaic**: its terms prohibit commercial reproduction. It is not
  used.

## Candidate upgrades

These are not integrated, and their licences and access are not yet verified:
- Higher-resolution licensed imagery (commercial providers, SLA aerial imagery).
- Sentinel-2 cloud-free composites. These would need every contributing scene recorded, per spec.
