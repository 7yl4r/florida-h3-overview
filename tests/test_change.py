"""Break detection over long, gappy records."""

import numpy as np

from florida_h3.change import _design_matrix, _fscan, _fscan_masked, detect_breaks


def test_masked_scan_matches_per_cell_scan():
    # The vectorised scan must equal _fscan run on each cell's observed rows.
    rng = np.random.default_rng(0)
    n, cells = 90, 12
    t = np.arange(n) * 16.0
    X = _design_matrix(t, 2, True)
    Y = 0.5 + 0.2 * np.sin(2 * np.pi * t / 365.25)[:, None] \
        + rng.normal(0, 0.03, (n, cells))
    Y[50:, 3] += 0.3                        # one cell with a real step
    W = rng.random((n, cells)) > 0.3
    best_p, best_f, best_step = _fscan_masked(X, Y, W)
    for c in range(cells):
        rows = np.flatnonzero(W[:, c])
        k, f, step = _fscan(t[rows], Y[rows, c:c + 1], 2, True)
        assert rows[k[0]] == best_p[c]
        assert np.isclose(f[0], best_f[c])
        assert np.isclose(step[0], best_step[c])


def test_break_late_in_a_long_record_is_found():
    # v1 grouped cells by an int64 bitmask of observed bins, which overflows
    # past 63 bins: a break after bin ~63 could never be found.
    rng = np.random.default_rng(1)
    n, cells = 614, 6
    bins = list(range(n))
    t = np.arange(n) * 16.0
    ndvi = 0.6 + 0.1 * np.sin(2 * np.pi * t / 365.25)[:, None] \
        + rng.normal(0, 0.02, (n, cells))
    ndvi[400:, :] -= 0.25                   # a clear loss at bin 400
    ndvi[rng.random((n, cells)) < 0.2] = np.nan
    out = detect_breaks(ndvi, bins, n_sim=50)
    assert np.all(np.abs(out["break_bin"] - 400) <= 2), out["break_bin"]
    assert np.all(out["break_magnitude"] < -0.2)
    assert out["method"][0].startswith("harmonic_fscan_v2")
