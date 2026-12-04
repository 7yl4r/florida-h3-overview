"""Index formulas for the seagrass (WAVI) and mangrove (MVI) indices."""

import numpy as np

from florida_h3.constants import INDICES
from florida_h3.features import compute_indices


def _refl(**bands):
    base = {b: np.array([0.05], dtype=np.float32)
            for b in ("blue", "green", "red", "nir", "swir1", "swir2")}
    base.update({k: np.array([v], dtype=np.float32) for k, v in bands.items()})
    return base


def test_index_set():
    assert "nbr" not in INDICES
    assert {"wavi", "mvi"} <= set(INDICES)


def test_wavi_matches_villa_formula():
    nir, blue = 0.30, 0.04
    out = compute_indices(_refl(nir=nir, blue=blue))
    expect = 1.5 * (nir - blue) / (nir + blue + 0.5)
    assert np.isclose(out["wavi"][0], expect, atol=1e-6)


def test_mvi_matches_baloloy_formula_and_is_undefined_over_water():
    # Mangrove-like canopy: NIR well above green, SWIR1 modestly above it.
    out = compute_indices(_refl(green=0.05, nir=0.35, swir1=0.10))
    assert np.isclose(out["mvi"][0], (0.35 - 0.05) / (0.10 - 0.05), atol=1e-5)
    # Open water: SWIR1 below green, so the index is undefined.
    water = compute_indices(_refl(green=0.06, nir=0.02, swir1=0.01))
    assert np.isnan(water["mvi"][0])
    # A near-zero denominator is clipped, not allowed to explode.
    spike = compute_indices(_refl(green=0.05, nir=0.60, swir1=0.0611))
    assert spike["mvi"][0] == 20
