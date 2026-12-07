"""End-to-end test of derive.py against a small synthetic h3 cache."""

import json

import numpy as np
import pytest

from florida_h3.bins import bins_for_year
from florida_h3.campaign import Campaign
from florida_h3.composite import save_composite
from florida_h3.derive import write_derived, write_series
from florida_h3.grid import build_grids
from florida_h3.binary import read_block

# A small AOI entirely inside South Florida so the res-7 grid is tiny.
AOI_GEOJSON = {
    "type": "FeatureCollection",
    "features": [{
        "type": "Feature",
        "properties": {},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[
                [-81.10, 25.45], [-80.90, 25.45], [-80.90, 25.60],
                [-81.10, 25.60], [-81.10, 25.45],
            ]],
        },
    }],
}

CAMPAIGN_JSON = {
    "schema_version": 1,
    "name": "synthetic test",
    "slug": "test-synthetic",
    "description": "tiny AOI for derive tests",
    "aoi": {"path": "test.geojson", "buffer_km": 0},
    "analysis": {"crs": "EPSG:3086", "pixel_size": 90, "detail_pixel_size": 30},
    "resolutions": {"overview": 7, "detail": 8, "region_res": 4},
    "years": {"start": 2017, "end": 2017, "build": [2017]},
    "temporal": {"epoch": "2000-01-01", "bin_days": 16},
    "sources": {
        "stac_endpoint": "https://example.com/stac",
        "collection": "landsat-c2-l2",
        "platforms": ["landsat-8"],
    },
    "processing": {"min_valid_fraction": 0.25, "max_scene_cloud": 85.0,
                   "max_pixel_cloud": 90.0, "max_scenes_per_composite": 12,
                   "composite_stat": "median"},
    "output": {"root": "data/florida"},
    "events": [],
}


@pytest.fixture
def synth(tmp_path):
    campaigns = tmp_path / "campaigns"
    campaigns.mkdir()
    (campaigns / "test.geojson").write_text(json.dumps(AOI_GEOJSON))
    (campaigns / "test.json").write_text(json.dumps(CAMPAIGN_JSON, indent=2))
    c = Campaign.load(str(campaigns / "test.json"))
    grids = build_grids(c, resolutions=(7,))
    assert len(grids[7]) > 0, "synthetic AOI holds no res-7 cells"
    n_cells = len(grids[7])
    bins_ = bins_for_year(2017)
    # Save a short series with a trend and a step break halfway.
    mid = len(bins_) // 2
    for i, b in enumerate(bins_[:10]):
        trend = 0.02 * i
        step = 0.15 if i >= mid else 0.0
        ndvi = np.clip(0.6 + trend + step + 0.01 * np.arange(n_cells), -0.9, 0.9)
        nir = 0.5 * (1 + ndvi) / 2
        red = 0.5 * (1 - ndvi) / 2
        reduced = {
            "refl": {"blue": np.full(n_cells, 0.1, np.float32),
                     "green": np.full(n_cells, 0.1, np.float32),
                     "red": red.astype(np.float32),
                     "nir": nir.astype(np.float32),
                     "swir1": np.full(n_cells, 0.1, np.float32),
                     "swir2": np.full(n_cells, 0.1, np.float32)},
            "valid_fraction": np.ones(n_cells, np.float32),
            "n_obs": np.full(n_cells, 3, np.int32),
            "observed": np.full(n_cells, True),
        }
        save_composite(c.h3_path(2017, 7, b), 7, 2017, b, reduced)
    return c, grids[7], bins_[:10]


def test_derive_manifest(synth):
    c, grid, bins_ = synth
    manifest = write_derived(c, resolutions=(7,), years=[2017])
    assert manifest["campaign_hash"] == c.hash
    assert manifest["aoi_hash"] == c.aoi_hash
    assert manifest["overview"]["nCells"] == len(grid)
    assert manifest["overview"]["res"] == 7
    # The manifest records every bin overlapping the campaign year.
    assert manifest["bins"] == sorted(int(b) for b in bins_for_year(2017))
    # The overview bundle only carries the bins actually cached.
    assert manifest["overview"]["nBins"] == len(bins_)
    # The manifest records the full method spec string.
    assert any(m.startswith("harmonic_fscan_v2") for m in manifest["methods"])
    assert [a["key"] for a in manifest["analysis"]] == [
        "trend", "trendz", "amp", "phase", "peaks", "r2", "anom",
    ]
    assert (c.derived_dir / "manifest.json").exists()


def test_derive_bundle_fields(synth):
    c, grid, _ = synth
    write_derived(c, resolutions=(7,), years=[2017])
    path = c.derived_dir / "derived_res7.bin.gz"
    desc, data = read_block(str(path))
    assert desc["tier"] == "derived"
    assert desc["resolution"] == 7
    assert desc["nCells"] == len(grid)
    # Per-cell derived fields.
    for field in ("cell.trend_slope", "cell.trend_intercept", "cell.ndvi_mean",
                  "cell.ndvi_std", "cell.observed_fraction"):
        assert field in data, f"missing {field}"
    # Cellraw counts.
    assert "cellraw.n_obs_total" in data
    assert "cellraw.n_bins" in data
    # Whole-record trend/season assessment, one field per index.
    for field in ("cell.trend.ndvi", "cell.trendz.ndvi", "cell.amp.ndvi",
                  "cell.phase.ndvi", "cell.r2.ndvi", "cell.anom.ndvi",
                  "cell.mean.ndvi", "cell.std.ndvi"):
        assert field in data, f"missing {field}"
    assert "cellraw.anomp.ndvi" in data
    assert desc["cells"] and desc["cellraws"]
    # Change fields on the single pseudo-period.
    assert "break_bin" in data
    assert "break_score" in data
    assert "method" in data
    assert desc["changeMethods"]
    assert data["observed"].shape == (1, len(grid))


def test_series_spans_the_record(synth):
    c, grid, bins_ = synth
    manifest = write_series(c, years=[2017])
    assert manifest["kind"] == "series"
    assert manifest["res"] == 7
    assert manifest["bins"] == [int(b) for b in bins_]
    assert sum(r["nCells"] for r in manifest["regions"]) == len(grid)
    seen = set()
    for item in manifest["regions"]:
        desc, data = read_block(str(c.derived_dir / "series" / item["file"]))
        assert desc["tier"] == "series"
        assert desc["nPeriods"] == len(bins_)
        assert [p["bin"] for p in desc["periods"]] == [int(b) for b in bins_]
        assert desc["indices"] == list(c.indices)
        assert desc["bands"] == []
        assert data["index.ndvi"].shape == (len(bins_), item["nCells"])
        seen.update(desc["ids"])
    assert seen == {str(cell) for cell in grid.cells}
    # The derived fit and the series see the same periods, so anomp indices
    # from the derived bundle address series periods directly.
    derived = write_derived(c, resolutions=(7,), years=[2017])
    assert derived["overview"]["nBins"] == len(manifest["bins"])


def test_partial_year_manifest_matches_bundle(synth):
    # A partial year (the current one) has calendar bins with no composite
    # yet.  The manifest must list the bundle's periods, not the calendar's,
    # or the viewer indexes past the end of the bundle.
    from florida_h3.composite import load_composite
    from florida_h3.export import export_year
    from florida_h3.binary import read_descriptor

    c, grid, cached = synth
    composites = []
    for b in bins_for_year(2017):
        path = c.h3_path(2017, 7, b)
        if path.exists():
            _, refl, sup = load_composite(str(path))
            composites.append((b, 7, {"refl": refl, **sup}))
    out = c.year_product(2017)
    info = export_year(c, {7: grid}, composites, bins_for_year(2017), 2017,
                       out)
    manifest = info["manifest"]
    desc = read_descriptor(str(out / manifest["overview"]["file"]))
    assert len(bins_for_year(2017)) > len(cached)
    assert [p["bin"] for p in manifest["periods"]] == [int(b) for b in cached]
    assert [p["bin"] for p in manifest["periods"]] == [
        p["bin"] for p in desc["periods"]]


def test_derive_band_means_and_partial_rebuild(synth):
    c, grid, bins_ = synth
    write_derived(c, resolutions=(7,), years=[2017])
    desc, data = read_block(str(c.derived_dir / "derived_res7.bin.gz"))
    for band in c.bands:
        assert f"cell.mean.{band}" in data and f"cell.std.{band}" in data
    fields = {f["name"]: f for f in desc["fields"]}

    def value(name):
        f = fields[name]
        return f["min"] + data[name].astype(np.float64) * f["scale"]

    # Blue is a constant 0.1 in the fixture.
    assert np.allclose(value("cell.mean.blue"), 0.1, atol=1e-3)
    assert np.allclose(value("cell.std.blue"), 0.0, atol=1e-3)
    overview = json.loads((c.derived_dir / "manifest.json").read_text())["overview"]

    # Rebuilding only res 8 keeps the res-7 overview from the previous run.
    n8 = len(build_grids(c, resolutions=(8,))[8])
    for b in bins_:
        reduced = {
            "refl": {band: np.full(n8, 0.2, np.float32) for band in c.bands},
            "valid_fraction": np.ones(n8, np.float32),
            "n_obs": np.full(n8, 2, np.int32),
            "observed": np.full(n8, True),
        }
        save_composite(c.h3_path(2017, 8, b), 8, 2017, b, reduced)
    manifest = write_derived(c, resolutions=(8,), years=[2017])
    assert manifest["overview"] == overview
    assert manifest["methods"] == desc["changeMethods"]
    assert manifest["regions"] and all(r["res"] == 8 for r in manifest["regions"])
