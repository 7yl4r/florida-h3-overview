# Florida H3 Overview

Southern half of Florida plus Florida EEZ waters — an H3 hexagon time-series
overview application.

This repository is intentionally separate from the frozen Rookery Bay pilot at
`../h3lab`. The pilot stays live and unchanged at `26c042f`; no more production
pushes are planned.

**Start here:** [PLAN.md](PLAN.md)

## Scope

Southern half of Florida (boundary at 27.4°N) plus Florida EEZ waters, as a
single polygon AOI computed in EPSG:3086 (Florida Albers). The committed AOI
covers ~239,655 km² (land ~42,694 km², EEZ ~197,462 km²).

## Status

Campaign configuration, pipeline, viewer, tests, and vendored `h3lab` code are
in place. Years 2000-2026 are built, and the deployed viewer shows the whole
record (trend by default).

**Start here:** [PLAN.md](PLAN.md)

## Layout

```text
campaigns/   Florida campaign configuration and AOI (committed)
src/         Florida pipeline code (vendored from h3lab, then evolved)
viewer/      Florida viewer (static HTML/JS; served over HTTP)
tests/       Tests for campaign loading, grids, manifests, and reproducibility
.github/     CI and optional GitHub Pages deploy workflows
data/        Generated products and caches (gitignored)
dist/        Deploy staging (gitignored)
```

## Source data

### Imagery

All imagery is **Landsat Collection 2 Level-2 surface reflectance**
(`landsat-c2-l2`) from the
[Microsoft Planetary Computer STAC API](https://planetarycomputer.microsoft.com/api/stac/v1).
These are USGS atmospherically corrected scenes with 30 m pixels. Asset URLs
are signed by Planetary Computer, and the signatures expire after about 45
minutes; the mosaic step re-signs them as needed. No account or key is
required.

| Platform | Sensor | Years used | Scenes |
|---|---|---|---|
| Landsat 5 | TM | 2000–2011 | 3,509 |
| Landsat 7 | ETM+ | 2000–2023 | 6,552 |
| Landsat 8 | OLI/TIRS | 2013–2026 | 5,098 |
| Landsat 9 | OLI-2/TIRS-2 | 2021–2026 | 1,828 |

That is 16,987 distinct scenes from 2000 through November 2026, counting only
scenes that intersect the AOI and have scene cloud cover ≤ 85%.

Six bands are used: blue, green, red, NIR, SWIR1 and SWIR2. Centre wavelengths
are 482, 562, 655, 865, 1610 and 2200 nm. TM/ETM+ and OLI asset names differ
(for example, `nir` versus `nir08`), and `constants.py` maps them to one set.
Digital numbers are converted to reflectance with the Collection 2 scaling
`DN × 0.0000275 − 0.2`.

### Masking and compositing

- **Pixel mask:** the `QA_PIXEL` band. A pixel is dropped if it is flagged as
  fill, dilated cloud, cirrus, cloud, cloud shadow or snow/ice. A scene whose
  QA band cannot be read is dropped entirely.
- **Time bins:** 16-day bins counted from 2000-01-01, 617 bins in total.
- **Mosaic:** each bin is a per-pixel median of every unmasked scene in it, on
  an EPSG:3086 (Florida Albers) grid. The grid is 90 m for the res-7 overview
  and 30 m for res-8 detail.
- **Hex values:** each H3 cell takes the mean of the mosaic pixels inside it.
  A pixel counts only if it is valid in all six bands. A cell counts as
  observed in a bin only if at least 25% of its pixels are valid; otherwise the
  bin is missing for that cell.
- **Unused settings:** `max_pixel_cloud` and `max_scenes_per_composite` in the
  campaign file are recorded in product metadata but are not applied by the
  current pipeline.

### Indices

These are computed per cell from the band means:

| Index | Bands | Measures |
|---|---|---|
| NDVI | NIR, red | greenness |
| NDWI (McFeeters 1996) | green, NIR | open water |
| MNDWI (Xu 2006) | green, SWIR1 | open water |
| NDMI | NIR, SWIR1 | canopy moisture |
| NBR | red, SWIR2 | burn / bare substrate |
| SAVI (L = 0.2) | NIR, red | soil-adjusted greenness |

### Area of interest

`campaigns/florida-south.geojson` is built by `tools/make_aoi.py` from two
inputs:

- the U.S. Census 2024 1:500k state boundary (`cb_2024_us_state_500k`)
- the U.S. EEZ polygon

The AOI is southern Florida land, plus a 10 km coastal buffer, plus the part
of the U.S. EEZ within 200 nautical miles of Florida. It is clipped at
27.4° N. Intersecting with the U.S. EEZ keeps the AOI out of Bahamian and
Cuban waters. The input files are not committed; the generated AOI is.

### Products

| Product | Detail |
|---|---|
| Res-7 overview | 48,472 cells (deployed) |
| Res-8 detail | 341,671 cells in 170 res-4 regions (local only) |
| Whole-record layer | per-cell trend, harmonic season fit, record means and standard deviations of every band and index, and a detected break (`harmonic_fscan_v2`) |
| Per-bin series | the full series behind the whole-record layer, sharded by region |

Event markers (Hurricanes Irma and Ian, and the 2020 COVID-19 shutdown) come
from the campaign file.

### Known caveats

- **Sensor change:** Landsat 7 ETM+ and Landsat 8 OLI are not
  cross-calibrated in this pipeline. When Landsat 8 enters in 2013, it
  produces a step that shows up as a positive NDVI "trend" over open water,
  and many detected breaks fall in 2013.
- **Landsat 7 stripes:** since May 2003, Landsat 7 scenes have had
  scan-line-corrector-off gaps. The median compositing fills most of these
  where other scenes overlap.
- **Thin coverage:** many offshore cells are cloud-masked in most bins, so
  their whole-record statistics rest on fewer observations. The inspector
  shows the observation count for each cell.

## Data

Generated data belongs under `data/florida/` and is not committed. The catalog
at `data/florida/catalog.json` is the viewer entry point. The demo product from
the frozen pilot lives at `data/florida/demo/2017/`.

## Build and test

Requires `/home/tylar/miniconda3/bin/python` (Python 3.13) with the geospatial
and STAC stack.

```bash
# validate everything (lint, tests, viewer JS syntax)
make check

# run just the pytest suite
make test

# serve the repo over HTTP and open the viewer
make serve          # http://127.0.0.1:8000/viewer/florida.html?catalog=../data/florida/catalog.json
```

## Deploy

The viewer is a static HTML/JS app that must be served over HTTP (browsers block
`fetch()` on `file://`).

```bash
# validate, then publish the viewer + whole-record data to the gh-pages branch
make deploy         # -> https://tylar.info/florida-h3-overview/florida.html
```

`make deploy` runs the full validation suite before pushing, so a failed test or
syntax error blocks the deploy.

### GitHub Actions

- `.github/workflows/ci.yml` — runs pytest, py_compile, and viewer JS syntax
  checks on every push/PR to `main`.
- `.github/workflows/pages.yml` — optional GitHub Pages deploy workflow (no
  longer required; `make deploy` handles publishing locally).

`data/` is gitignored and local-only on `main`. `make deploy` publishes the
whole-record products (the derived res-7 layer and the per-cell series) to the
`gh-pages` branch; year products and the demo stay local.

The viewer shows the whole record only: trend is the default layer, and every
other map layer is a per-cell summary of 2000-present (season fit, record
means of each index and band, variability, detected break). There is no year
selector or timeline; clicking a cell fetches its full per-bin series.

For local testing, serve the repo and pass the catalog path explicitly:

```bash
make serve          # http://localhost:8000/viewer/florida.html
open "http://localhost:8000/viewer/florida.html?catalog=../data/florida/catalog.json"
```

One-time: set GitHub Pages source to 'Deploy from a branch' → `gh-pages` in
repository settings (Pages tab). After that, `make deploy` is all you need — no
browser status-checking required.

## Non-goals for now

- No changes to the pilot repository.
- No per-shard repositories.
- No statewide res 9 build.

## Provenance

Vendored `h3lab` code comes from `/home/tylar/repos/h3lab` at commit `26c042f`;
see [docs/PROVENANCE.md](docs/PROVENANCE.md).
