# Test fixtures

Everything here is **synthetic** and must never be presented as satellite imagery.

- `targets/silhouette_card.png`: a generated black-and-white *target* drawing (the thing being
  reconstructed). Regenerate it with `sg_satellite.targets.silhouette_card()`.
- Synthetic rasters for the pipeline tests are generated at test time by
  `sg_satellite.ingestion.fixture.FixtureProvider`, labelled `SYNTHETIC TEST FIXTURE - NOT SATELLITE IMAGERY`.
