# Licensing and provenance

This is a working summary, not legal advice. Re-check the linked terms before any public or
commercial release.

## Copernicus Sentinel-2 imagery

- **Terms:** Legal Notice on the use of Copernicus Sentinel Data and Service Information
  (<https://sentinel.esa.int/documents/247904/690755/Sentinel_Data_Legal_Notice>), under the EU
  Copernicus data policy (Delegated Regulation (EU) No 1159/2013).
- **What it allows:** free, full and open access. Use, reproduction, distribution and modification
  are permitted, provided the attribution notice is kept. The data comes without warranty.
- **Required notice:** "Contains modified Copernicus Sentinel data [year]". Mosaics modify the
  data. Every manifest lists the exact notices for the scenes it used under `attribution`.
- This is open access with conditions, so it is not described anywhere as unrestricted.

## URA planning-area boundary

- **Licence:** Singapore Open Data Licence v1.0 (<https://data.gov.sg/open-data-licence>).
  Attribution is recorded in `data/boundaries/*.provenance.json`.

## Animations and audio

- Bad Apple!! (the video and the song) is copyrighted. `fetch-video` can download it at the user's
  request; the file, its frames and any renders stay in git-ignored `data/` and are **never**
  committed. `source.json` records the URL, video id, uploader and checksum. The user is
  responsible for having the rights to use and publish anything made from it.
- Source audio is treated as unlicensed for redistribution unless you say otherwise.

## What is stored where

- Every `imagery_sources` row records provider, scene id, acquisition date, GSD, licence name and
  URL, usage constraints and attribution.
- Every tile links to its source.
- Every manifest repeats the sources it used.
- The synthetic test fixture is labelled `SYNTHETIC TEST FIXTURE - NOT SATELLITE IMAGERY` with
  `synthetic: true`. Library builds refuse to mix it with real sources.
- Imagery, tiles, frames and renders are not committed to git (see `.gitignore`). `docs/poc/` holds
  a few small, downsized report images that carry the Copernicus attribution.
