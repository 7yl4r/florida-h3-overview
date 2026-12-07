"""Per-cell trend, season and residual assessment of the whole record.

The model is a level, a linear trend and a harmonic season:

    y = a + b (t - mean t) + sum_k [c_k cos(2 pi k t) + d_k sin(2 pi k t)]

where ``t`` is decimal years.  Three harmonics (annual, semi-annual and
four-monthly terms) let the season take a general shape: a single wet-season
peak, a double peak, a sharp green-up with a slow decline, and so on.  The
record has ~23 sixteen-day composites a year, so that shape is well
identified.  (The pilot this was ported from had two composites a year and
could only fit a wet-minus-dry offset.)

A cell gets the full three-harmonic season only when it has at least
``MIN_HARMONIC_OBS`` composites spread over at least ``MIN_MONTHS_COVERED``
calendar months; with gaps that large the higher harmonics would swing freely
through the unobserved months.  Other cells with at least ``MIN_FIT_OBS``
composites fall back to the annual harmonic alone.

``trend`` is ``b``.  The season metrics come from the fitted seasonal curve
over one year: ``amp`` is half its peak-to-trough range, ``phase`` is the
month (fractional, 1-13) of its highest point, and ``peaks`` is how many
distinct peaks it has (a peak must rise at least ``PEAK_PROMINENCE`` of the
range above the troughs either side).  ``r2`` is the share of the record
explained by trend plus season, and ``anom`` is the largest residual in units
of the cell's own residual scatter; its period is exported separately so the
biography can name the composite.
"""

from __future__ import annotations

from datetime import date

import numpy as np

# A level, a slope and one annual harmonic: below eight composites the
# residual scale has too few degrees of freedom to say anything.
MIN_FIT_OBS = 8
# The full seasonal shape needs a well-spread record.
HARMONICS = 3
MIN_HARMONIC_OBS = 24
MIN_MONTHS_COVERED = 10
PEAK_PROMINENCE = 0.1
# The seasonal curve is evaluated on this many points per year.
SEASON_GRID = 73   # 5-day steps

# The assessment layers the viewer builds from the exported per-cell fields.
# Ranges are fixed display spans in index units so the ramp and legend cannot
# disagree, and so two resolutions stay comparable.
SPECS = [
    {"key": "trend", "label": "trend", "unit": "/yr", "range": [-0.015, 0.015],
     "ramp": "diff", "rank": "asc", "rankLabel": "steepest decline",
     "desc": "Least-squares slope of the index through the record, in index "
             "units per year. Negative is browning/loss, positive is "
             "greening/recovery."},
    {"key": "trendz", "label": "trend significance", "unit": "\u03c3",
     "range": [-4, 4], "ramp": "diff", "rank": "asc",
     "rankLabel": "steepest significant decline",
     "desc": "Trend divided by its own standard error. A large number means "
             "the slope is well constrained by the record, not merely large."},
    {"key": "amp", "label": "seasonal amplitude", "unit": "",
     "range": [0, 0.25], "ramp": "veg", "rank": "desc",
     "rankLabel": "largest seasonal swing",
     "desc": "Half the peak-to-trough range of the fitted seasonal curve. A "
             "cell with a big number has a strong seasonal cycle; a flat one "
             "has none."},
    {"key": "phase", "label": "seasonal peak", "unit": "", "range": [1, 13],
     "ramp": "phase", "cyclic": True, "rank": "desc",
     "rankLabel": "latest seasonal peak",
     "desc": "Time of year the fitted seasonal curve is highest, shown as a "
             "month. Where the season has two peaks this is the higher one."},
    {"key": "peaks", "label": "seasonal peaks", "unit": "/yr",
     "range": [1, 3], "ramp": "fire", "rank": "desc",
     "rankLabel": "most seasonal peaks",
     "desc": "Number of distinct peaks in the fitted seasonal curve. One is a "
             "single growing season; two or more is a double season, such as "
             "a spring flush and a late-summer one, or a crop rotation."},
    {"key": "r2", "label": "seasonal fit R\u00b2", "unit": "",
     "range": [0, 1], "ramp": "frac", "rank": "asc",
     "rankLabel": "least predictable record",
     "desc": "Share of the record explained by trend plus season. Low values "
             "are erratic cells: disturbance, regime change, or too few good "
             "composites."},
    {"key": "anom", "label": "largest anomaly", "unit": "\u03c3",
     "range": [0, 4], "ramp": "fire", "rank": "desc",
     "rankLabel": "largest single anomaly",
     "desc": "Largest residual from the fitted trend and season, in units of "
             "the cell's own residual scatter. Hover a cell for the composite."},
]

METRICS = ("trend", "trendz", "amp", "phase", "peaks", "r2", "anom")


def _period_time(p: dict) -> float:
    """Decimal year for one period.

    The date is preferred because it is exact for bins that straddle a year
    boundary.  Month is only a fallback for hand-written test periods.
    """
    raw = p.get("date")
    if raw:
        try:
            d = date.fromisoformat(str(raw)[:10])
            start = date(d.year, 1, 1)
            end = date(d.year + 1, 1, 1)
            return d.year + (d - start).days / (end - start).days
        except ValueError:
            pass
    year = float(p.get("year") or 0)
    month = float(p.get("month") or 6)
    return year + (month - 0.5) / 12.0


def _design(periods: list[dict], harmonics: int = HARMONICS) -> np.ndarray:
    """Rows of [1, t', cos 2pi t, sin 2pi t, ...] with t' centred."""
    t = np.array([_period_time(p) for p in periods], dtype=np.float64)
    cols = [np.ones_like(t), t - t.mean()]
    for k in range(1, harmonics + 1):
        cols += [np.cos(2 * np.pi * k * t), np.sin(2 * np.pi * k * t)]
    return np.column_stack(cols)


def _period_month(p: dict) -> int:
    t = _period_time(p)
    return min(int((t - np.floor(t)) * 12), 11)


def _solve(X, y, finite):
    """Per-cell least squares on the rows each cell observed."""
    n_cells = y.shape[1]
    k = X.shape[1]
    xtx = np.zeros((n_cells, k, k), dtype=np.float64)
    xty = np.zeros((n_cells, k), dtype=np.float64)
    for p in range(X.shape[0]):
        m = finite[p]
        if not m.any():
            continue
        x = X[p]
        xtx[m] += np.outer(x, x)
        xty[m] += x * y[p][m, None]
    # pinv, not solve: a short or degenerate record yields a singular normal
    # matrix, and the result is masked out by the caller anyway.
    xtxi = np.linalg.pinv(xtx)
    beta = np.einsum("cij,cj->ci", xtxi, xty)
    return beta, xtxi


def _season_shape(beta: np.ndarray, harmonics: int):
    """amp, peak month and peak count of each cell's seasonal curve."""
    u = np.arange(SEASON_GRID) / SEASON_GRID
    basis = []
    for k in range(1, harmonics + 1):
        basis += [np.cos(2 * np.pi * k * u), np.sin(2 * np.pi * k * u)]
    curve = beta[:, 2:2 + 2 * harmonics] @ np.array(basis)   # (cells, grid)
    hi = curve.max(axis=1)
    lo = curve.min(axis=1)
    amp = (hi - lo) / 2.0
    peak = curve.argmax(axis=1)
    phase = 1.0 + 12.0 * peak / SEASON_GRID

    # Peaks: circular local maxima that rise PEAK_PROMINENCE of the range
    # above the lower of the troughs either side of them.
    left = np.roll(curve, 1, axis=1)
    right = np.roll(curve, -1, axis=1)
    is_max = (curve > left) & (curve >= right)
    peaks = np.where(amp > 1e-9, 1, 0).astype(np.float64)
    multi = np.where(is_max.sum(axis=1) > 1)[0]
    for c in multi:
        idx = np.flatnonzero(is_max[c])
        v = curve[c]
        span = hi[c] - lo[c]
        kept = 0
        for j, m in enumerate(idx):
            prev = idx[j - 1]
            nxt = idx[(j + 1) % len(idx)]
            seg_l = np.take(v, np.arange(prev, m + (SEASON_GRID if prev >= m else 0)),
                            mode="wrap")
            seg_r = np.take(v, np.arange(m, nxt + (SEASON_GRID if nxt <= m else 0) + 1),
                            mode="wrap")
            prom = v[m] - max(seg_l.min(), seg_r.min())
            if prom >= PEAK_PROMINENCE * span:
                kept += 1
        peaks[c] = max(kept, 1)
    return amp, phase, peaks


def fit_series(values, periods, observed=None) -> dict:
    """Fit one index through time, per cell.

    ``values`` is ``(nPeriods, nCells)``; missing values and periods not marked
    observed are dropped cell by cell.  Returns a dict of ``(nCells,)`` arrays:
    trend, trendz, amp, phase (fractional month), peaks, r2, anom (|z|),
    anom_p (period index, -1 when none), and harmonics (season terms used).
    """
    y = np.asarray(values, dtype=np.float64)
    n_periods, n_cells = y.shape

    finite = np.isfinite(y)
    if observed is not None:
        finite &= np.asarray(observed, dtype=bool)
    n = finite.sum(axis=0)

    months = np.array([_period_month(p) for p in periods])
    covered = np.zeros(n_cells, dtype=np.int64)
    for m in range(12):
        sel = months == m
        if sel.any():
            covered += finite[sel].any(axis=0)
    full = (n >= MIN_HARMONIC_OBS) & (covered >= MIN_MONTHS_COVERED)

    # Fit both models and keep the full season where the record supports it.
    fits = {}
    for h in (1, HARMONICS):
        X = _design(periods, h)
        beta, xtxi = _solve(X, y, finite)
        fits[h] = (X, beta, xtxi)
    X1, b1, i1 = fits[1]
    Xh, bh, ih = fits[HARMONICS]
    fitted = np.where(full[None, :], Xh @ bh.T, X1 @ b1.T)
    k = np.where(full, Xh.shape[1], X1.shape[1])

    resid = np.where(finite, y - fitted, 0.0)
    ss_res = np.einsum("pc,pc->c", resid, resid)
    mean = np.divide(np.where(finite, y, 0.0).sum(axis=0), n,
                     out=np.full(n_cells, np.nan), where=n > 0)
    ss_tot = np.where(finite, (y - mean) ** 2, 0.0).sum(axis=0)

    df = n - k
    ok = n >= MIN_FIT_OBS
    with np.errstate(invalid="ignore", divide="ignore"):
        sigma2 = np.divide(ss_res, df, out=np.full(n_cells, np.nan),
                           where=df > 0)
        sigma = np.sqrt(np.clip(sigma2, 0.0, None))
        var_b = np.where(full, ih[:, 1, 1], i1[:, 1, 1])
        se = np.sqrt(np.clip(sigma2 * var_b, 0.0, None))
        trend = np.where(full, bh[:, 1], b1[:, 1])
        trendz = np.divide(trend, se, out=np.full(n_cells, np.nan),
                           where=se > 1e-12)
        r2 = 1.0 - np.divide(ss_res, ss_tot, out=np.full(n_cells, np.nan),
                             where=ss_tot > 1e-12)

    amp1, phase1, peaks1 = _season_shape(b1, 1)
    amph, phaseh, peaksh = _season_shape(bh, HARMONICS)
    amp = np.where(full, amph, amp1)
    peak_month = np.where(full, phaseh, phase1)
    peaks = np.where(full, peaksh, peaks1)

    # The largest departure from the cell's own fitted habit.
    with np.errstate(invalid="ignore", divide="ignore"):
        absz = np.divide(np.abs(resid), sigma[None, :],
                         out=np.full_like(resid, np.inf),
                         where=sigma[None, :] > 1e-12)
    absz = np.where(finite, absz, -np.inf)
    anom_p = np.argmax(absz, axis=0)
    anom = absz[anom_p, np.arange(n_cells)]
    flat = sigma < 1e-12
    anom = np.where(np.isfinite(anom) & ~flat, anom, np.nan)
    anom_p = np.where(np.isfinite(anom), anom_p, -1)

    out = {
        "trend": trend,
        "trendz": trendz,
        "amp": amp,
        "phase": peak_month,
        "peaks": peaks,
        "r2": r2,
        "anom": anom,
    }
    for key in out:
        out[key] = np.where(ok, out[key], np.nan)
    # A peak with no swing is not a season.
    out["phase"] = np.where(ok & (amp > 1e-6), out["phase"], np.nan)
    out["peaks"] = np.where(ok & (amp > 1e-6), out["peaks"], np.nan)
    out["anom_p"] = np.where(ok, anom_p, -1).astype(np.int64)
    out["harmonics"] = np.where(ok, np.where(full, HARMONICS, 1), 0).astype(np.int64)
    return out


def analyse(periods, index_values, observed) -> tuple[dict, dict]:
    """Assessment fields for one block.

    Returns ``(cell, cellraw)``: quantised float fields keyed
    ``metric.index`` and raw integer fields keyed ``name.index``.  Both are per
    cell, so they follow the change-layer shape rather than the period-major
    shape.  The record mean and standard deviation ship alongside the fit so
    the "record mean" and "stability" layers do not need a separate source.
    """
    cell: dict[str, np.ndarray] = {}
    cellraw: dict[str, np.ndarray] = {}
    obs = np.asarray(observed, dtype=bool)

    for name, values in index_values.items():
        y = np.asarray(values, dtype=np.float64)
        fit = fit_series(y, periods, obs)
        for metric in METRICS:
            cell[f"{metric}.{name}"] = fit[metric]
        cellraw[f"anomp.{name}"] = fit["anom_p"]
        cellraw[f"harm.{name}"] = fit["harmonics"]

        finite = np.isfinite(y) & obs
        n = finite.sum(axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = np.divide(np.where(finite, y, 0.0).sum(axis=0), n,
                             out=np.full(y.shape[1], np.nan), where=n > 0)
        cell[f"mean.{name}"] = mean
        # Population standard deviation, matching the old stability layer.
        dev = np.where(finite, y - mean[None, :], 0.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            var = np.divide((dev * dev).sum(axis=0), n,
                            out=np.full(y.shape[1], np.nan), where=n > 0)
        cell[f"std.{name}"] = np.sqrt(np.clip(var, 0.0, None))

    return cell, cellraw
