"""Harmonic season fit: shape, peak timing and the sparse-record fallback."""

from datetime import date, timedelta

import numpy as np

from florida_h3.analysis import fit_series


def _periods(n_years=6):
    d0 = date(2000, 1, 1)
    out = []
    for b in range(n_years * 23):
        d = d0 + timedelta(days=16 * b)
        out.append({"date": d.isoformat(), "year": d.year, "month": d.month})
    return out


def _t(periods):
    t = []
    for p in periods:
        d = date.fromisoformat(p["date"])
        t.append(d.year + (d - date(d.year, 1, 1)).days / 365.25)
    return np.array(t)


def test_single_peak_timing_and_amplitude():
    P = _periods()
    t = _t(P)
    # Peak at 0.6 of the year (early August), amplitude 0.1, trend +0.01/yr.
    y = 0.4 + 0.01 * (t - t.mean()) + 0.1 * np.cos(2 * np.pi * (t - 0.6))
    f = fit_series(y[:, None], P)
    assert np.isclose(f["trend"][0], 0.01, atol=1e-3)
    assert np.isclose(f["amp"][0], 0.1, atol=5e-3)
    assert abs(f["phase"][0] - (1 + 12 * 0.6)) < 0.3
    assert f["peaks"][0] == 1
    assert f["harmonics"][0] == 3


def test_double_season_is_resolved():
    P = _periods()
    t = _t(P)
    # Two peaks a year (semi-annual term dominates), the first slightly higher.
    y = 0.4 + 0.08 * np.cos(4 * np.pi * (t - 0.2)) + 0.02 * np.cos(2 * np.pi * (t - 0.2))
    f = fit_series(y[:, None], P)
    assert f["peaks"][0] == 2
    assert abs(f["phase"][0] - (1 + 12 * 0.2)) < 0.4
    assert f["r2"][0] > 0.99


def test_sparse_record_falls_back_to_annual_harmonic():
    P = _periods()
    t = _t(P)
    y = 0.4 + 0.1 * np.cos(2 * np.pi * (t - 0.6))
    obs = np.zeros(len(P), dtype=bool)
    obs[::12] = True                      # ~12 composites over six years
    f = fit_series(y[:, None], P, obs[:, None])
    assert f["harmonics"][0] == 1
    assert np.isfinite(f["amp"][0]) and f["peaks"][0] == 1
