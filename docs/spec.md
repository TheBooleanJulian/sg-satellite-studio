# SG Satellite Studio --- Claude Code Build Specification

**Document type:** Product requirements + technical implementation
brief\
**Version:** 1.0\
**Date:** 7 December 2026\
**Project name:** SG Satellite Studio\
**Primary showcase:** Bad Apple!! --- Singapore Satellite Edition

------------------------------------------------------------------------

## 1. Instructions to Claude Code

You are the lead engineer responsible for building **SG Satellite
Studio**, a reusable satellite-image photomosaic generator focused
initially on Singapore.

Treat this document as the source of truth for product scope and
acceptance criteria. Your job is to inspect the repository, produce an
implementation plan, and then build the application in tested,
incremental milestones.

### Required working approach

1.  **Inspect before changing.** Check the existing repository,
    installed tools, runtime versions, package managers, and any
    existing code. Preserve useful existing work.
2.  **Plan before major implementation.** Summarise the current state,
    proposed changes, dependencies, risks, and tests before undertaking
    a substantial milestone.
3.  **Build a working vertical slice first.** Prioritise a functioning
    command-line photomosaic prototype over a polished frontend.
4.  **Do not fake integrations.** If a data provider, API, credential,
    or imagery licence is unavailable, implement a clearly labelled
    adapter/interface and a local test fixture. Never present synthetic
    or placeholder data as real satellite imagery.
5.  **Use real, traceable source imagery.** Every production tile must
    retain its source, acquisition date where available,
    licence/provenance, and geographic footprint.
6.  **Test algorithmic work.** Include unit tests, integration tests,
    deterministic fixtures, and performance benchmarks for the matching
    pipeline.
7.  **Keep the project runnable.** Maintain setup instructions,
    environment variable examples, migrations, and reproducible
    development commands.
8.  **Do not over-engineer the MVP.** Start with a modular monolith: one
    web application, one API, and one background worker. Keep clear
    module boundaries so components can be separated later if necessary.
9.  **Update documentation as you build.** Maintain `README.md`,
    architecture notes, data-source/licensing notes, and a milestone
    checklist.
10. **Do not expose secrets.** Use environment variables and
    `.env.example`; never commit API keys, tokens, credentials, or
    private imagery.

At the beginning, report: - Repository structure and existing stack. -
Any conflicts between the repository and this specification. - Missing
credentials or external data required. - A milestone-based
implementation plan. - The first small, testable milestone you recommend
implementing.

Then proceed with implementation in manageable increments. Do not stop
after producing a plan unless a critical decision or credential is
genuinely required.

------------------------------------------------------------------------

## 2. Product vision

Build a web application that converts an arbitrary video or animation
into a **photomosaic made from real satellite or aerial imagery of
Singapore**.

The first showcase recreates the visual effect of "Bad Apple!! but every
frame is real satellite imagery", using Singapore imagery. The
application must also support user-supplied animations, not only Bad
Apple!!.

The output should: - Preserve the source animation's timing and
recognisable shapes. - Reconstruct each frame using a grid of
satellite-image tiles. - Track the geographical origin of every selected
tile. - Provide a synchronised map showing locations used in each
frame. - Produce an MP4 and machine-readable geographical metadata.

### Product modes

1.  **Generator:** Upload an animation, configure the photomosaic,
    render it, and export results.
2.  **Showcase:** A dedicated Bad Apple!! Singapore project with
    synchronised playback, map, and statistics.

### Core principles

-   Real imagery only for production output; no AI-generated satellite
    textures.
-   Every tile is geographically traceable.
-   Source and licence metadata must be retained.
-   Avoid unnecessary tile repetition while preserving visual
    similarity.
-   Rendering must run as a background job and support progress
    reporting.
-   Re-running the same project with the same inputs and settings should
    produce the same tile assignments, unless the user explicitly
    enables nondeterministic behaviour.
-   The system must distinguish **source ground sampling distance
    (GSD)** from rendered tile dimensions.

------------------------------------------------------------------------

## 3. MVP scope and non-goals

### MVP must include

-   Singapore-wide imagery ingestion, subject to available coverage and
    licensing.
-   Mainland Singapore and offshore islands wherever valid imagery is
    available.
-   A configurable Singapore coverage boundary dataset.
-   Satellite tile generation and metadata storage.
-   Video import and frame extraction.
-   Grayscale/luminance-based photomosaic matching.
-   Duplicate avoidance within each frame.
-   Basic tile reuse/diversity penalties across frames.
-   Full video rendering with optional source audio.
-   Per-frame tile-to-coordinate records.
-   A basic web dashboard and project workflow.
-   A map view showing tile locations and current-frame selections.
-   Export of MP4, frame previews, and tile assignment metadata.

### Explicitly defer unless needed

-   Public multi-user accounts and billing.
-   Real-time streaming rendering.
-   AI image generation or semantic scene understanding.
-   Automatic camera-path animation.
-   Mobile-native applications.
-   Complex distributed compute orchestration.
-   Paid imagery procurement or commercial licensing negotiations.
-   Advanced colour-aware matching beyond a basic optional mode.

Do not let deferred features block the MVP.

------------------------------------------------------------------------

## 4. Proposed technology stack

Use the following defaults unless repository constraints make them
unsuitable.

  -----------------------------------------------------------------------
  Layer                   Preferred technology    Purpose
  ----------------------- ----------------------- -----------------------
  Frontend                Next.js, React,         Web interface
                          TypeScript              

  Styling                 Tailwind CSS            UI styling

  Map                     MapLibre GL JS          Interactive
                                                  geographical display

  Backend API             Python, FastAPI         Project and processing
                                                  API

  Image processing        OpenCV, Pillow, NumPy   Frame and tile
                                                  processing

  Geospatial              Rasterio, GDAL,         Raster and vector
                          GeoPandas, Shapely      operations

  Spatial database        PostgreSQL + PostGIS    Geospatial metadata

  Matching                NumPy + SciPy           Feature matching and
                                                  assignment

  Video                   FFmpeg / ffprobe        Decode and encode

  Job queue               Redis + RQ              Background jobs

  Object storage          S3-compatible storage;  Images and exports
                          Cloudflare R2 in        
                          deployment              

  Tests                   pytest; frontend test   Automated validation
                          framework appropriate   
                          to repo                 

  Local development       Docker Compose where    Reproducible services
                          practical               
  -----------------------------------------------------------------------

### Architecture decision

Start as a **modular monolith**: - `apps/web`: Next.js frontend. -
`services/api`: FastAPI service. - `services/worker`: background job
runner. - `engine`: Python processing modules. - PostgreSQL/PostGIS and
Redis as supporting services.

Do not introduce microservices without a demonstrated need.

------------------------------------------------------------------------

## 5. High-level architecture

``` text
                         ┌──────────────────────────┐
                         │       Next.js Web        │
                         │ Dashboard / Generator    │
                         │ Player / Map / Library   │
                         └────────────┬─────────────┘
                                      │ REST API
                         ┌────────────▼─────────────┐
                         │        FastAPI           │
                         │ Projects / Jobs / Export │
                         └──────┬─────────────┬─────┘
                                │             │
                         ┌──────▼─────┐ ┌─────▼──────┐
                         │ PostgreSQL │ │   Redis    │
                         │ + PostGIS  │ │   Queue    │
                         └────────────┘ └─────┬──────┘
                                              │
                                    ┌─────────▼─────────┐
                                    │ Background Worker│
                                    └─────────┬─────────┘
                                              │
                 ┌────────────────────────────┼──────────────────────┐
                 │                            │                      │
        ┌────────▼────────┐         ┌─────────▼────────┐   ┌─────────▼────────┐
        │ Imagery Ingestion│         │ Photomosaic Engine│   │ Video Renderer   │
        │ Clip / Reproject │         │ Features / Match │   │ Compose / FFmpeg │
        │ Tile / Catalogue │         │ Assignment        │   │ Audio / Export   │
        └────────┬────────┘         └─────────┬────────┘   └─────────┬────────┘
                 │                            │                      │
                 └────────────────────────────┴──────────────────────┘
                                              │
                                    ┌─────────▼─────────┐
                                    │ Object Storage    │
                                    │ Sources / Tiles   │
                                    │ Frames / Videos   │
                                    └───────────────────┘
```

------------------------------------------------------------------------

## 6. Geographical coverage and coordinate standards

### Coverage

The target geography is Singapore, including: - Mainland Singapore. -
Jurong Island. - Sentosa. - Pulau Ubin. - Pulau Tekong. - Southern
Islands. - Other Singapore-administered offshore islands where the
chosen authoritative boundary dataset and imagery support inclusion.

Do not hand-code an incomplete list as the authoritative coverage
definition. Use a maintained GeoJSON or equivalent boundary dataset.
Record the source, version/date, coordinate reference system, and
licence of the boundary data.

### Coordinate systems

-   Store geographic geometries in WGS84 (`EPSG:4326`) for interchange
    and map display.
-   Use an appropriate projected CRS for Singapore for metric
    operations, distance calculations, raster clipping, and tile
    generation. Confirm the appropriate EPSG code from authoritative
    Singapore geospatial documentation rather than guessing.
-   Preserve the original raster CRS and transform metadata.
-   Never calculate metric distances directly from longitude/latitude
    degrees.

### Geographical association

A tile may intersect multiple planning areas or islands. Store its
geometry and derive area associations using spatial intersections. Do
not assume every tile belongs to exactly one planning area.

------------------------------------------------------------------------

## 7. Imagery acquisition and provenance

### Source strategy

Implement a provider-adapter architecture. The first provider should be
Copernicus Sentinel-2, subject to data access and licence checks.

Potential sources: - Copernicus Sentinel-2 imagery. - Licensed
high-resolution aerial or satellite imagery in a later phase. - Other
open imagery only after verifying its terms and technical suitability.

OneMap is a geographical reference and map service, not a substitute for
satellite imagery.

The NUS 2023 Singapore satellite mosaic may be useful for evaluation or
prototyping, but its stated terms prohibit commercial reproduction. Do
not use it in production or redistribute it unless the relevant rights
are confirmed.

### Provider adapter interface

Create a documented abstraction similar to:

``` python
class ImageryProvider:
    def search_scenes(self, coverage, date_range, cloud_cover_max):
        raise NotImplementedError

    def download_scene(self, scene_id, destination):
        raise NotImplementedError

    def get_provenance(self, scene_id):
        raise NotImplementedError
```

Provider-specific code must remain isolated from the rest of the engine.

### Ingestion pipeline

1.  Search scenes intersecting the Singapore coverage boundary.
2.  Filter by date, cloud cover, available bands, resolution, and
    licence.
3.  Download or stream the required assets.
4.  Validate files and metadata.
5.  Apply cloud and shadow masks where supported.
6.  Reproject to the selected local projected CRS.
7.  Clip to Singapore coverage.
8.  Generate analysis tiles and display tiles.
9.  Compute tile features.
10. Store imagery, metadata, and provenance.
11. Record failed, partial, and successful ingestion states.

### Important data rules

-   Scene-level cloud percentage is not a pixel-level cloud mask.
-   Preserve source acquisition date and source identifiers.
-   Do not silently blend different acquisition dates. If creating a
    composite, record all contributing scenes and the compositing
    method.
-   Never claim 10 m resolution for bands or products that do not have
    that native resolution.
-   Do not upscale low-resolution data and describe it as
    higher-resolution imagery.
-   Track nodata, clouds, shadows, water, and invalid pixels.
-   Reject or flag tiles with excessive invalid/cloud coverage.
-   Respect provider rate limits and terms.
-   Keep licence metadata attached to every source and derived tile.

------------------------------------------------------------------------

## 8. Tile library

### Initial defaults

These are configurable prototype settings, not permanent constraints.

  Setting                                            Initial value
  ------------------------- --------------------------------------
  Tile aspect ratio                                           16:9
  Display tile dimensions                              160 × 90 px
  Initial frame grid                                        12 × 7
  Cells per frame                                               84
  Initial candidate pool                20--50 candidates per cell
  Preview format                                              WebP
  Source/analysis format           Preserve suitable source format
  Geographic metadata         WGS84 geometry plus projected bounds

The tile dimensions in pixels are display dimensions. Geographic
footprint and source GSD must be stored independently.

### Tile feature extraction

Calculate and persist: - Mean luminance. - Luminance histogram. -
Luminance standard deviation / contrast. - Edge density. - Texture
descriptor. - Dominant colour, if colour mode is enabled. - Valid-pixel
ratio. - Cloud/shadow score where available. - Source GSD. - Acquisition
date. - Source provider and scene identifier. - Geographic footprint and
centroid. - Planning-area/island associations.

Use normalised, documented feature scales so that matching weights are
interpretable.

### Tile identity and storage

-   Use stable UUIDs or stable deterministic identifiers.
-   Store image objects separately from database rows.
-   Store a checksum for integrity and deduplication.
-   Preserve original source assets where permitted.
-   Generate smaller preview derivatives for the UI.
-   Never infer a tile's location from its filename.

------------------------------------------------------------------------

## 9. Video and animation ingestion

### Supported inputs

-   MP4
-   MOV
-   WebM
-   GIF
-   PNG image sequences

Use FFmpeg and ffprobe for video inspection and decoding.

### Project settings

Provide configurable: - Source video. - Output frame rate. - Output
width and height. - Start/end trim. - Frame sampling strategy. - Grid
columns and rows. - Tile aspect/crop behaviour. - Grayscale or colour
target mode. - Matching weights. - Tile reuse/diversity preferences. -
Output codec and quality. - Audio inclusion and audio offset.

Default output resolution: 1920 × 1080.\
Default grid: 12 × 7.\
Default tile display dimensions: 160 × 90 px.

Do not force a source video into 16:9 without offering a crop/letterbox
decision. Preserve aspect ratio or make the chosen transformation
explicit.

### Frame extraction

For each sampled frame: 1. Decode at the requested timestamp. 2. Apply
the configured aspect-ratio transformation. 3. Resize to the target
canvas. 4. Divide into grid cells. 5. Calculate target features per
cell. 6. Persist frame metadata and preview.

The source frame rate and the processed frame rate may differ. Store the
actual timestamp of every processed frame so the final video can be
reconstructed accurately.

------------------------------------------------------------------------

## 10. Photomosaic matching engine

This is the core intellectual property of the application. Keep it
independent of the API and UI.

### Initial matching model

For target cell `c` and candidate tile `t`, calculate a weighted cost:

``` text
cost(t, c) =
    w_luminance * luminance_distance
  + w_contrast   * contrast_distance
  + w_texture    * texture_distance
  + w_edges      * edge_density_distance
  + w_cloud      * cloud_penalty
  + w_reuse      * reuse_penalty
  + w_temporal   * temporal_penalty
  + w_geo        * geographic_concentration_penalty
```

Lower cost is better.

Initial priorities: 1. Luminance similarity should dominate. 2. Contrast
and texture should refine the match. 3. Invalid/cloudy tiles should be
penalised or excluded. 4. Tile reuse should be discouraged but not
prohibited across the entire video. 5. Geographic diversity should be
encouraged without sacrificing all visual quality.

### Matching stages

**Stage A --- Candidate retrieval** - Precompute tile features. -
Vectorise comparisons using NumPy. - Retrieve the top K candidate tiles
for each target cell. - Avoid repeatedly decoding source images during
matching.

**Stage B --- Frame-level assignment** - Use a global assignment
algorithm such as SciPy's linear sum assignment / Hungarian algorithm. -
Prevent duplicate tile IDs within a frame by default. - Support
configurable duplicate policy for cases where the tile library is
smaller than the frame grid. - Apply reuse penalties based on recent and
cumulative usage.

**Stage C --- Temporal refinement** - Track tile usage across adjacent
frames. - Penalise excessive rapid reuse or visual flicker. - Allow
temporal smoothing to be tuned or disabled. - Do not force neighbouring
cells to use geographically adjacent locations: this is a photomosaic,
not a continuous camera route.

**Stage D --- Optional refinement** - Add colour-aware matching. - Add
perceptual feature descriptors only after the baseline is benchmarked. -
Compare visual quality and processing time against the baseline.

### Determinism

Use a fixed seed and deterministic tie-breaking. Store: - Algorithm
version. - Feature version. - Weights. - Candidate pool settings. -
Random seed, if applicable. - Tile library version/snapshot. - Source
frame hashes.

A project should be reproducible from these values.

### Matching metrics

Keep separate: - Raw weighted cost. - Normalised similarity score. -
Frame-level aggregate score. - Project-level aggregate score.

Do not label a score as a percentage match unless its normalisation is
clearly defined and validated. The UI should explain the metric.

------------------------------------------------------------------------

## 11. Composition and rendering

For every output frame: 1. Load assigned tile images. 2. Resize/crop
each tile to the cell dimensions. 3. Apply optional conservative
luminance correction. 4. Composite the cells in grid order. 5. Save a
lossless or high-quality intermediate frame. 6. Record the assignment
manifest.

Brightness correction must be configurable and conservative. It must not
make source imagery misleading or erase its visual character.

### FFmpeg export

Support: - MP4 H.264 as default. - Optional H.265 and WebM if codecs are
available. - Configurable quality/bitrate. - Optional source audio. -
Correct audio/video duration and offset. - Accurate frame rate and
timestamps.

Keep the source audio separate from image matching. Do not assume the
source audio is licensed for redistribution. The user is responsible for
having rights to uploaded audio/video.

### Export bundle

Each completed project should be able to export: - Final MP4. - Frame
previews. - Per-frame JSON assignment manifest. - CSV tile usage
report. - Project settings JSON. - Source/provenance report. - Optional
thumbnail/contact sheet.

------------------------------------------------------------------------

## 12. Geographical explorer

Use MapLibre GL JS for the map interface. Integrate OneMap or another
permitted basemap/data source only after verifying current API terms and
access requirements.

### Map layers

-   Singapore coverage boundary.
-   Planning-area boundaries.
-   Island boundaries where available.
-   All tile centroids or footprints.
-   Current-frame tile locations.
-   Historical tile usage heatmap.
-   Optional tile clusters at low zoom.

### Playback synchronisation

When the player changes frame: - Update the current frame number and
timestamp. - Highlight the selected tile locations. - Show tile
footprints or centroids. - Update current planning-area/island
summaries. - Allow clicking a tile to inspect its source image and
provenance.

For performance, do not render thousands of individual DOM markers. Use
vector/geospatial layers, clustering, or equivalent efficient map
rendering.

### Tile detail panel

Display: - Tile ID. - Source/provider. - Scene identifier. - Acquisition
date. - Source GSD. - Geographic coordinates/bounds. - Planning areas
intersected. - Cloud/valid-pixel score. - Frames in which the tile was
used. - Licence/provenance information.

------------------------------------------------------------------------

## 13. Database design

Use PostgreSQL + PostGIS. Adapt the schema to the chosen ORM/migration
framework, but preserve these entities and relationships.

### Core entities

**projects** - `id` - `name` - `description` - `source_asset_id` -
`settings` JSONB - `status` - `created_at` - `updated_at`

**assets** - `id` - `project_id` nullable for shared library assets -
`asset_type` - `storage_path` - `checksum` - `mime_type` -
`size_bytes` - `metadata` JSONB

**imagery_sources** - `id` - `provider` - `source_name` -
`scene_identifier` - `acquisition_date` - `source_gsd_m` -
`licence_name` - `licence_url` - `usage_constraints` - `metadata` JSONB

**satellite_tiles** - `id` - `source_id` - `image_asset_id` - `bounds`
PostGIS geometry - `centroid` PostGIS geometry - `mean_luminance` -
`contrast` - `texture_score` - `edge_density` - `cloud_score` -
`valid_pixel_ratio` - `feature_version` - `metadata` JSONB

**animation_frames** - `id` - `project_id` - `frame_number` -
`timestamp_ms` - `preview_asset_id` - `match_score` - `metadata` JSONB

**frame_tile_assignments** - `frame_id` - `tile_id` - `cell_x` -
`cell_y` - `match_cost` - `metadata` JSONB - Unique constraint on
`(frame_id, cell_x, cell_y)`

**jobs** - `id` - `project_id` - `job_type` - `status` - `progress` -
`stage` - `error_message` - `started_at` - `completed_at` - `metadata`
JSONB

Add spatial indexes to tile geometries and appropriate indexes for
project/frame lookups. Use migrations; do not rely on automatic table
creation in production.

------------------------------------------------------------------------

## 14. API requirements

Use `/api/v1` versioning.

  Method   Endpoint                   Purpose
  -------- -------------------------- -------------------------
  POST     `/projects`                Create project
  GET      `/projects`                List projects
  GET      `/projects/{id}`           Project detail
  PATCH    `/projects/{id}`           Update project
  POST     `/projects/{id}/source`    Upload source video
  POST     `/projects/{id}/process`   Start processing
  GET      `/jobs/{id}`               Job status/progress
  POST     `/jobs/{id}/cancel`        Cancel job
  GET      `/projects/{id}/frames`    List frames
  GET      `/frames/{id}/tiles`       Frame tile assignments
  GET      `/tiles/{id}`              Tile detail
  GET      `/projects/{id}/map`       Geographical usage data
  POST     `/projects/{id}/export`    Start export
  GET      `/exports/{id}`            Export status/result
  GET      `/health`                  Health check

Requirements: - Validate request payloads. - Return consistent error
structures. - Use pagination for large collections. - Use signed URLs or
authorised object access for private assets. - Do not expose local
filesystem paths to clients. - Make long-running operations
asynchronous. - Support job cancellation where safe. - Log job IDs and
project IDs for traceability.

------------------------------------------------------------------------

## 15. Frontend product requirements

Build five primary sections.

### A. Dashboard

-   Recent projects.
-   Project status.
-   Quick-create action.
-   Tile library summary.
-   Recent jobs and failures.

### B. Generator

-   Upload/select source animation.
-   Configure frame range and frame rate.
-   Configure output resolution and grid.
-   Choose imagery collection/library.
-   Configure matching weights.
-   Configure tile diversity/reuse.
-   Preview representative frames.
-   Start, monitor, and cancel rendering.

### C. Satellite Library

-   Browse/search tiles.
-   Filter by source, date, planning area, island, cloud score, and GSD.
-   Inspect tile image and provenance.
-   Show tile on map.
-   Show tile usage across projects.

### D. Geographical Explorer

-   Interactive Singapore map.
-   Planning-area/island filters.
-   Current-frame selections.
-   Historical usage heatmap.
-   Tile detail inspection.

### E. Showcase Player

-   Bad Apple!! Singapore project.
-   Video player with timeline and frame stepping.
-   Synchronized map.
-   Original/reconstructed comparison.
-   Current-frame statistics.
-   Project-level coverage statistics.
-   Download/export controls.

### UI guidance

-   Prioritise a clean desktop workflow.
-   Make processing status and errors visible.
-   Avoid showing fabricated statistics while a project is unprocessed.
-   Distinguish measured values from estimates.
-   Provide empty states and useful error messages.
-   Keep advanced matching options under an expandable settings section.
-   Ensure the player remains usable when map data is unavailable.

------------------------------------------------------------------------

## 16. Background jobs and pipeline states

Use Redis + RQ initially. Define explicit stages:

1.  `upload_complete`
2.  `probe_source`
3.  `extract_frames`
4.  `prepare_target_features`
5.  `prepare_tile_candidates`
6.  `match_frames`
7.  `compose_frames`
8.  `encode_video`
9.  `generate_reports`
10. `completed`

A job should store: - Current stage. - Numeric progress. - Start and
finish times. - Error details. - Retry count. - Relevant asset IDs. -
Configuration snapshot.

Jobs must be idempotent where practical. A retry should not create
duplicate frame records or orphaned output assets.

Support resuming from the last completed safe stage. Persist
intermediate results and stage completion metadata.

------------------------------------------------------------------------

## 17. Security, licensing, and responsible data handling

-   Keep API keys and tokens in environment variables.
-   Include `.env.example` with placeholders only.
-   Validate uploaded file type, size, and media metadata.
-   Use safe filenames and generated storage keys.
-   Prevent path traversal.
-   Restrict access to project assets if authentication is introduced.
-   Do not expose provider credentials to the browser.
-   Record imagery licence and usage constraints at ingestion.
-   Do not redistribute imagery unless its licence permits it.
-   Do not use imagery whose terms are unknown.
-   Do not describe open access as unrestricted commercial reuse.
-   Keep user-uploaded source media private by default.
-   Provide a way to delete projects and their derived assets.

------------------------------------------------------------------------

## 18. Testing and quality requirements

### Unit tests

-   Coordinate transformations.
-   Boundary clipping.
-   Tile generation.
-   Cloud/valid-pixel filtering.
-   Feature extraction.
-   Luminance distance.
-   Candidate retrieval.
-   Duplicate prevention.
-   Global assignment.
-   Temporal penalty.
-   Frame composition.
-   Metadata serialisation.

### Integration tests

-   Ingest a small licensed/test raster fixture.
-   Generate tiles and database records.
-   Process a short sample video.
-   Match all frames.
-   Render a short MP4.
-   Retrieve map data for a frame.
-   Export the assignment manifest.

### Deterministic tests

Given the same: - Input frame. - Tile library snapshot. - Matching
configuration. - Algorithm version. - Random seed.

The engine should return the same tile assignment.

### Visual regression fixtures

Include small, clearly labelled test fixtures that are not
misrepresented as Singapore satellite imagery. Use them to test the
algorithm independently of external data availability.

### Performance benchmarks

Benchmark at least: - Tile feature extraction throughput. - Candidate
retrieval latency. - Matching time per frame. - Composition time per
frame. - Total render time for 100 frames. - Memory use for a
representative job.

Do not promise fixed performance targets until measured on the actual
development hardware.

------------------------------------------------------------------------

## 19. Initial repository structure

Use this structure unless the existing repository has a sound
equivalent.

``` text
sg-satellite-studio/
├── apps/
│   └── web/
│       ├── app/
│       ├── components/
│       ├── features/
│       │   ├── dashboard/
│       │   ├── generator/
│       │   ├── player/
│       │   ├── explorer/
│       │   └── library/
│       └── lib/
├── services/
│   ├── api/
│   └── worker/
├── engine/
│   ├── ingestion/
│   ├── geospatial/
│   ├── tiling/
│   ├── features/
│   ├── matching/
│   ├── composition/
│   └── rendering/
├── database/
│   └── migrations/
├── data/
│   ├── boundaries/
│   ├── source/
│   └── processed/
├── projects/
│   └── bad-apple-singapore/
├── scripts/
├── tests/
│   ├── fixtures/
│   ├── unit/
│   ├── integration/
│   └── benchmarks/
├── docs/
│   ├── architecture.md
│   ├── imagery-sources.md
│   ├── licensing.md
│   ├── api.md
│   └── development-plan.md
├── docker-compose.yml
├── .env.example
├── README.md
└── CLAUDE.md
```

Do not commit large satellite imagery, generated videos, secrets, or
temporary frames to Git. Configure `.gitignore` and document local data
directories.

------------------------------------------------------------------------

## 20. Milestone implementation plan

### Milestone 0 --- Repository reconnaissance and project setup

-   Inspect repository and local environment.
-   Confirm Python and Node versions.
-   Choose package managers and lockfiles.
-   Establish linting, formatting, type checking, and tests.
-   Create architecture and development documentation.
-   Add `.env.example` and `.gitignore`.
-   Set up Docker Compose for PostgreSQL/PostGIS and Redis if
    appropriate.

**Exit criteria:** A clean local setup with documented commands and
passing baseline checks.

### Milestone 1 --- Satellite data foundation

-   Implement provider interface.
-   Implement Sentinel-2 discovery/download adapter, or a clearly
    documented first-stage adapter if credentials/access are
    unavailable.
-   Import a permitted Singapore coverage boundary.
-   Reproject and clip imagery.
-   Generate georeferenced tiles.
-   Extract and store tile metadata/features.
-   Build a CLI command to inspect tile coverage.

**Exit criteria:** A real, traceable tile library with geographic
footprints and source provenance.

### Milestone 2 --- Single-frame photomosaic prototype

-   Load one image/frame.
-   Divide it into a configurable grid.
-   Calculate target cell features.
-   Retrieve candidate tiles.
-   Implement baseline luminance matching.
-   Compose one output photomosaic.
-   Export assignment CSV/JSON.

**Exit criteria:** One reproducible frame generated from real Singapore
imagery, with every cell traceable to its tile.

### Milestone 3 --- Matching optimisation

-   Implement global assignment.
-   Prevent duplicate tiles within a frame.
-   Add reuse and geographical diversity penalties.
-   Add optional temporal matching.
-   Add benchmarks and visual comparisons.
-   Tune default weights from measured results.

**Exit criteria:** A short animation segment with recognisable target
shapes and controlled repetition.

### Milestone 4 --- Full video processing

-   Add FFmpeg probing and frame extraction.
-   Add frame timestamps and source aspect handling.
-   Process the full showcase video.
-   Compose frames.
-   Encode MP4.
-   Add optional source audio.
-   Generate reports and reproducibility metadata.

**Exit criteria:** A complete Bad Apple!! Singapore video export.

### Milestone 5 --- Geographical intelligence

-   Import planning-area and island boundaries.
-   Associate tiles spatially.
-   Build frame map endpoint.
-   Build current-frame map layer.
-   Synchronise map and player.
-   Add usage and coverage statistics.

**Exit criteria:** Selecting a video frame highlights its actual tile
locations on the map.

### Milestone 6 --- Web application

-   Implement dashboard.
-   Implement project creation and upload.
-   Implement generator settings.
-   Implement background job status.
-   Implement satellite library.
-   Implement geographical explorer.
-   Implement showcase player and export controls.

**Exit criteria:** A user can create, process, inspect, and export a
project through the browser.

### Milestone 7 --- Hardening and release

-   Performance profiling.
-   Storage lifecycle and cleanup.
-   Failure recovery.
-   Security review.
-   Licensing/provenance review.
-   Deployment documentation.
-   Backup and restore documentation.
-   End-to-end test.

**Exit criteria:** Repeatable deployment and a documented operational
workflow.

------------------------------------------------------------------------

## 21. MVP acceptance criteria

The MVP is not complete until all of the following are demonstrated:

1.  A real imagery source covering Singapore has been ingested.
2.  The coverage includes mainland Singapore and available offshore
    island imagery.
3.  Every production tile has a geographic footprint and provenance
    record.
4.  A target animation can be imported.
5.  At least one frame can be reconstructed using satellite tiles.
6.  Duplicate tile use within a frame is prevented by default.
7.  A short animation segment can be rendered.
8.  The full showcase can be rendered when sufficient data and compute
    are available.
9.  A user can inspect the selected tile locations for a particular
    frame.
10. The final MP4 and machine-readable assignment manifest can be
    exported.
11. The same configuration produces reproducible assignments.
12. No placeholder imagery or invented geographical statistics are
    presented as real.

------------------------------------------------------------------------

## 22. First task: build the proof of concept

**Do this before building the full frontend.**

Create a Python CLI prototype with these commands (exact command syntax
may be refined):

``` bash
# Inspect the local environment and available imagery configuration
python -m sg_satellite.cli doctor

# Ingest a permitted imagery source and Singapore boundary
python -m sg_satellite.cli ingest --provider sentinel-2

# Generate tiles and extract features
python -m sg_satellite.cli build-library

# Create a single-frame photomosaic
python -m sg_satellite.cli mosaic \
  --input path/to/test-frame.png \
  --grid 12x7 \
  --output output/test-mosaic.png

# Render a short video segment
python -m sg_satellite.cli render \
  --input path/to/source-video.mp4 \
  --start 0 \
  --duration 5 \
  --output output/test-render.mp4

# Export tile assignment metadata
python -m sg_satellite.cli export-manifest \
  --project bad-apple-singapore \
  --output output/manifest.json
```

The CLI commands above are intended interfaces, not a requirement to
create a particular Python package layout if the repository has a better
established convention.

### First proof-of-concept deliverables

-   A single reconstructed frame.
-   A contact sheet of selected source tiles.
-   A CSV/JSON file containing tile IDs and coordinates.
-   A short rendered video segment.
-   A benchmark report.
-   A brief visual-quality assessment.
-   A list of imagery gaps, licensing constraints, and next steps.

### Questions to resolve through implementation, not guesswork

-   Is Sentinel-2's native spatial detail sufficient for a visually
    convincing result?
-   How many valid, sufficiently distinct tiles can be generated across
    Singapore?
-   What tile size and frame grid provide a useful balance between
    detail and diversity?
-   Does global assignment improve visual quality enough to justify its
    cost?
-   How much temporal penalty reduces flicker without making the
    animation sluggish?
-   What imagery source or resolution upgrade would produce the largest
    improvement?

Do not claim success based solely on a technically generated MP4.
Evaluate whether the original animation remains recognisable and whether
the satellite imagery is genuinely traceable.

------------------------------------------------------------------------

## 23. Definition of done for every milestone

Before marking any milestone complete:

-   Code is implemented, not merely scaffolded.
-   Relevant tests pass.
-   Formatting, linting, and type checks pass where configured.
-   Commands and environment requirements are documented.
-   No secrets or large generated assets are committed.
-   Errors are handled and logged.
-   Any incomplete external integration is explicitly documented.
-   A concise milestone report lists files changed, tests run, results,
    and remaining risks.

**Start with Milestone 0, then implement Milestone 1 and Milestone 2.
Prioritise proving the imagery and matching pipeline before investing in
the full user interface.**
