"""Change-point detection over a per-cell NDVI series.

Vendored from h3lab@26c042f (``src/h3lab/change.py``): a harmonic regression
with a linear trend and a step-regressor F-scan, with the threshold calibrated
by a simulated AR(1) null.  The campaign supplies the epoch and bin length, and
a multi-year series is fitted in continuous time.

v2 scans each cell over its own observed bins with a vectorised masked scan.
v1 grouped cells by an int64 bitmask of observed bins, which overflows past
63 bins, so a whole-record (600+ bin) series was only ever scanned over its
first ~63 bins.  Because nearly every cell now has a distinct observation
pattern, the null threshold is simulated once per observation count, using
the observation times of the first cell with that count.

This is deliberately a screening layer.  The stored fields record the algorithm
name, version and parameters so a value can be reproduced; the numbers are not
a substitute for event characterisation.
"""

from __future__ import annotations

from datetime import date

import numpy as np

from .bins import BIN_DAYS, EPOCH, bin_centre

YEAR_DAYS = 365.25
METHOD_ID = "harmonic_fscan_v2"
# Cells per masked-scan batch: bounds the (bins, cells, params) work arrays.
SCAN_CHUNK = 2048

DEFAULT_ALPHA = 0.01
DEFAULT_AR = 0.4
DEFAULT_N_SIM = 200
DEFAULT_SEED = 20260101
NULL_SIGMA = 0.03
NULL_AMPLITUDE = 0.35
NULL_LEVEL = 0.45

_THRESHOLD_CACHE: dict = {}


def _design_matrix(t_days: np.ndarray, n_harmonics: int,
                   trend: bool = True) -> np.ndarray:
    cols = [np.ones_like(t_days)]
    if trend:
        cols.append(t_days / YEAR_DAYS)
    for h in range(1, n_harmonics + 1):
        w = 2.0 * np.pi * h * t_days / YEAR_DAYS
        cols.append(np.sin(w))
        cols.append(np.cos(w))
    return np.column_stack(cols)


def _fscan(t_days: np.ndarray, Y: np.ndarray, n_harmonics: int,
           trend: bool = True):
    n, n_cells = Y.shape
    X = _design_matrix(t_days, n_harmonics, trend)
    p = X.shape[1]
    df = n - p - 1
    if df <= 0:
        z = np.zeros(n_cells)
        return np.zeros(n_cells, dtype=np.int64), z, z

    gram_inv = np.linalg.pinv(X.T @ X)
    beta = gram_inv @ (X.T @ Y)
    resid = Y - X @ beta
    rss_base = np.einsum("ij,ij->j", resid, resid)
    suffix = np.cumsum(Y[::-1], axis=0)[::-1]

    best_f = np.full(n_cells, -np.inf)
    best_k = np.zeros(n_cells, dtype=np.int64)
    best_step = np.zeros(n_cells)

    for k in range(2, n - 1):
        v = X[k:].sum(axis=0)
        d = (n - k) - float(v @ gram_inv @ v)
        if d <= 1e-9:
            continue
        c = suffix[k] - v @ beta
        ssr = (c * c) / d
        rss_step = rss_base - ssr
        with np.errstate(divide="ignore", invalid="ignore"):
            f = np.where(rss_step > 0.0, ssr / (rss_step / df),
                         np.where(ssr > 0.0, np.inf, 0.0))
        f = np.where(np.isfinite(f) | (f == np.inf), f, -np.inf)
        f = np.where(rss_step >= 0.0, f, -np.inf)
        better = f > best_f
        if np.any(better):
            best_f = np.where(better, f, best_f)
            best_k = np.where(better, k, best_k)
            best_step = np.where(better, c / d, best_step)
    return best_k, best_f, best_step


def _fscan_masked(X: np.ndarray, Y: np.ndarray, W: np.ndarray):
    """``_fscan`` for many cells at once, each over its own observed rows.

    ``X`` is the full design (n, p), ``Y`` the series (n, cells) and ``W`` the
    observed mask (n, cells).  Every cell is fitted only on its observed rows,
    and a step may start at any observed row with at least two observations
    before it and two from it onward -- the same candidates and statistic as
    running ``_fscan`` on that cell's observed rows alone.  Returns the period
    index of the best step (not the observation index), its F and its size.
    """
    n, n_cells = Y.shape
    p = X.shape[1]
    w = W.astype(np.float64)
    y = np.where(W, Y, 0.0)
    n_obs = w.sum(axis=0)
    df = n_obs - p - 1

    # Per-cell normal equations from the observed rows only.
    xx = (X[:, :, None] * X[:, None, :]).reshape(n, p * p)
    gram = (w.T @ xx).reshape(n_cells, p, p)
    gram_inv = np.linalg.pinv(gram)
    beta = np.einsum("cpq,cq->cp", gram_inv, (X.T @ y).T)
    resid = (y - X @ beta.T) * w
    rss_base = np.einsum("ij,ij->j", resid, resid)

    # Suffix sums from each row to the end: the step regressor's projections.
    wx = w[:, :, None] * X[:, None, :]                      # (n, cells, p)
    v = np.cumsum(wx[::-1], axis=0)[::-1]
    n_after = np.cumsum(w[::-1], axis=0)[::-1]
    s_after = np.cumsum(y[::-1], axis=0)[::-1]
    n_before = n_obs[None, :] - n_after

    d = n_after - np.einsum("ncp,cpq,ncq->nc", v, gram_inv, v)
    c = s_after - np.einsum("ncp,cp->nc", v, beta)
    ok = W & (n_before >= 2) & (n_after >= 2) & (d > 1e-9)
    with np.errstate(divide="ignore", invalid="ignore"):
        ssr = np.where(ok, c * c / d, 0.0)
        rss_step = rss_base[None, :] - ssr
        f = np.where(rss_step > 0.0, ssr / (rss_step / df[None, :]),
                     np.where(ssr > 0.0, np.inf, 0.0))
        step = np.where(ok, c / d, 0.0)
    f = np.where(ok & (rss_step >= 0.0) & ~np.isnan(f), f, -np.inf)

    best = np.argmax(f, axis=0)                 # first maximum, as in _fscan
    cols = np.arange(n_cells)
    return best, f[best, cols], step[best, cols]


def _null_threshold(t_days: np.ndarray, n_obs: int, alpha: float, ar: float,
                    n_sim: int, seed: int, n_harmonics: int,
                    trend: bool = True) -> float:
    key = (n_obs, t_days.tobytes(), alpha, ar, n_sim, seed, n_harmonics, trend)
    hit = _THRESHOLD_CACHE.get(key)
    if hit is not None:
        return hit

    rng = np.random.default_rng(seed)
    t = np.asarray(t_days, dtype=float)[:n_obs]
    phase = rng.uniform(0.0, 2.0 * np.pi, n_sim)
    noise = np.zeros((n_obs, n_sim))
    for i in range(1, n_obs):
        noise[i] = ar * noise[i - 1] + rng.normal(0.0, NULL_SIGMA, n_sim)
    Y = np.empty((n_obs, n_sim))
    for i in range(n_obs):
        Y[i] = (NULL_LEVEL
                + NULL_AMPLITUDE * np.sin(2.0 * np.pi * t[i] / YEAR_DAYS
                                          + phase)
                + noise[i])

    _, f, _ = _fscan(t_days, Y, n_harmonics, trend)
    thr = float(np.quantile(f, 1.0 - alpha))
    _THRESHOLD_CACHE[key] = thr
    return thr


def detect_breaks(ndvi_series: np.ndarray, bins_list=None,
                  epoch: date = EPOCH, bin_days: int = BIN_DAYS,
                  min_obs: int = 8, n_harmonics: int = 2, trend: bool = True,
                  alpha: float = DEFAULT_ALPHA, ar: float = DEFAULT_AR,
                  n_sim: int = DEFAULT_N_SIM, seed: int = DEFAULT_SEED,
                  min_score: float | None = None):
    ndvi_series = np.asarray(ndvi_series, dtype=np.float64)
    if ndvi_series.ndim == 1:
        ndvi_series = ndvi_series.reshape(-1, 1)
    n_periods, n_cells = ndvi_series.shape

    if bins_list is None:
        bins_list = list(range(n_periods))
    bins_list = [int(b) for b in bins_list]

    break_bin = np.full(n_cells, -1, dtype=np.int32)
    break_date = np.full(n_cells, "", dtype=object)
    break_magnitude = np.full(n_cells, np.nan, dtype=np.float32)
    break_score = np.full(n_cells, np.nan, dtype=np.float32)
    n_obs_used = np.zeros(n_cells, dtype=np.int32)

    method_spec = (f"{METHOD_ID}(harmonics={n_harmonics},trend={int(trend)},"
                   f"min_obs={min_obs},scan=step-dummy,fstat=partial-F,"
                   f"null=ar1(phi={ar}),nsim={n_sim},seed={seed},"
                   f"alpha={alpha})")
    method = np.array([method_spec] * n_cells, dtype=object)

    t_all = np.array(
        [(bin_centre(b, epoch, bin_days) - epoch).days for b in bins_list],
        dtype=float,
    )
    centres = [bin_centre(b, epoch, bin_days).isoformat() for b in bins_list]

    finite = np.isfinite(ndvi_series)
    n_obs_all = finite.sum(axis=0)
    n_obs_used[:] = n_obs_all

    X_all = _design_matrix(t_all, n_harmonics, trend)
    min_fit = max(min_obs, X_all.shape[1] + 2)
    eligible = np.flatnonzero(n_obs_all >= min_fit)
    bin_arr = np.asarray(bins_list, dtype=np.int64)

    # One null threshold per observation count.  The statistic's null depends
    # mainly on how many observations (and so candidate steps) a cell has;
    # simulating every distinct pattern is unaffordable on a 600-bin record.
    thresholds: dict = {}
    thr_by_n: dict[int, float] = {}
    if min_score is None:
        for n_obs in np.unique(n_obs_all[eligible]):
            rep = eligible[np.argmax(n_obs_all[eligible] == n_obs)]
            t = t_all[finite[:, rep]]
            thr = _null_threshold(t, int(n_obs), alpha, ar, n_sim, seed,
                                  n_harmonics, trend)
            thr_by_n[int(n_obs)] = thr
            thresholds[(int(n_obs), t.tobytes())] = thr

    for start in range(0, eligible.size, SCAN_CHUNK):
        cells = eligible[start:start + SCAN_CHUNK]
        best_p, best_f, best_step = _fscan_masked(
            X_all, ndvi_series[:, cells], finite[:, cells])
        thr = (np.full(cells.size, float(min_score)) if min_score is not None
               else np.array([thr_by_n[int(n)] for n in n_obs_all[cells]]))
        hit = best_f >= thr
        if not np.any(hit):
            continue
        break_bin[cells] = np.where(hit, bin_arr[best_p], -1).astype(np.int32)
        for cell, ok, period in zip(cells, hit, best_p):
            if ok:
                break_date[cell] = centres[period]
        break_magnitude[cells] = np.where(hit, best_step, np.nan).astype(np.float32)
        break_score[cells] = np.where(hit, best_f, np.nan).astype(np.float32)

    return {
        "break_bin": break_bin,
        "break_date": break_date,
        "break_magnitude": break_magnitude,
        "break_score": break_score,
        "n_obs_used": n_obs_used,
        "method": method,
        "method_spec": method_spec,
        "bins": bins_list,
        "thresholds": thresholds,
    }


def linear_trend(series: np.ndarray, bins_list=None, epoch: date = EPOCH,
                 bin_days: int = BIN_DAYS) -> tuple[np.ndarray, np.ndarray]:
    """Per-cell linear NDVI trend, in index units per year.

    Returns ``(slope, intercept)``.  Cells with fewer than three observations
    get NaN.  This is a description of the record, not a forecast.
    """
    series = np.asarray(series, dtype=np.float64)
    if series.ndim == 1:
        series = series.reshape(-1, 1)
    n_periods, n_cells = series.shape
    if bins_list is None:
        bins_list = list(range(n_periods))
    t = np.array([(bin_centre(int(b), epoch, bin_days) - epoch).days
                  for b in bins_list], dtype=float) / YEAR_DAYS

    finite = np.isfinite(series)
    count = finite.sum(axis=0)
    t_mean = np.where(count > 0,
                      np.nansum(np.where(finite, t[:, None], np.nan), axis=0)
                      / np.maximum(count, 1), np.nan)
    y_mean = np.where(count > 0, np.nansum(series, axis=0)
                      / np.maximum(count, 1), np.nan)
    dt = np.where(finite, t[:, None] - t_mean, 0.0)
    dy = np.where(finite, series - y_mean, 0.0)
    den = np.sum(dt * dt, axis=0)
    num = np.sum(dt * dy, axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        slope = np.where((count >= 3) & (den > 0), num / den, np.nan)
    intercept = y_mean - slope * t_mean
    return slope.astype(np.float32), intercept.astype(np.float32)
