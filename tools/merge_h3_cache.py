#!/usr/bin/env python3
"""Assemble a campaign's per-bin H3 cache from other campaigns' caches.

A cell's composite depends only on the mosaic pixels inside it, and every
campaign here shares one CRS, pixel size and CRS-origin-aligned raster.  So a
cell that is wholly inside two AOIs gets the same values from either build,
and a new AOI can reuse an old build wherever the two overlap.  This is how
the 28.2 N / 20-mile florida-south AOI is built: cells inside the archived
27.4 N / EEZ AOI come from that build's cache; the rest come from a fresh
build of the strip north of 27.3 N.

Sources are given in priority order.  Every target cell must be covered by
some source grid, or the tool stops.  Cells covered by more than one source
are compared as a check on the reuse.  The match is close but not bit-exact:
each build warps scenes onto the grid with GDAL's approximate transformer,
whose nearest-neighbour choice depends on the output extent, so about 1% of
pixels pick a neighbouring source pixel.  Cells at a source's own AOI edge
(different valid fraction) are skipped.  The rest must agree on the observed
flag, have a median band difference under one Landsat DN step (2.75e-5), and
have no more than MAX_OUTLIER_RATE of cell-bins beyond MAX_DIFF; otherwise
the tool stops.  Outliers do occur: a bin whose scene list differs between
the two builds (a scene dropped as unreadable, or catalogue changes between
build dates) has a different median there.

    PYTHONPATH=src python tools/merge_h3_cache.py \
        --target campaigns/florida-south.json \
        --source campaigns/build/florida-south-v1.json \
        --source campaigns/build/florida-north-strip.json
"""

from __future__ import annotations

import argparse
import sys

import numpy as np

from florida_h3.campaign import Campaign
from florida_h3.composite import load_composite, save_composite
from florida_h3.constants import BANDS
from florida_h3.grid import build_grids

DN_STEP = 2.75e-5   # one Collection 2 surface-reflectance DN
MAX_DIFF = 0.05     # cell-mean difference counted as an outlier
MAX_OUTLIER_RATE = 1e-3


def _index_map(target_cells, source_cells):
    """(target rows, source rows) for cells present in both grids."""
    pos = {str(c): i for i, c in enumerate(source_cells)}
    t_rows, s_rows = [], []
    for i, c in enumerate(target_cells):
        j = pos.get(str(c))
        if j is not None:
            t_rows.append(i)
            s_rows.append(j)
    return np.asarray(t_rows, dtype=np.int64), np.asarray(s_rows, dtype=np.int64)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True)
    ap.add_argument("--source", action="append", required=True)
    ap.add_argument("--force", action="store_true",
                    help="rewrite target cache files that already exist")
    ap.add_argument("--year", type=int, action="append",
                    help="merge only these years (default: every build year)")
    args = ap.parse_args()

    target = Campaign.load(args.target)
    sources = [Campaign.load(p) for p in args.source]
    t_grids = build_grids(target)
    s_grids = [build_grids(s) for s in sources]

    maps = {}
    for res, tg in t_grids.items():
        covered = np.zeros(len(tg), dtype=bool)
        maps[res] = []
        for k, sg in enumerate(s_grids):
            t_rows, s_rows = _index_map(tg.cells, sg[res].cells)
            maps[res].append((t_rows, s_rows))
            covered[t_rows] = True
            print(f"res {res}: {len(t_rows):,} of {len(tg):,} cells in "
                  f"{sources[k].slug}")
        if not covered.all():
            print(f"res {res}: {int((~covered).sum())} target cells are in no "
                  f"source grid", file=sys.stderr)
            return 1

    written = skipped = 0
    compared = obs_mismatch = 0
    diffs = []
    for year in (args.year or target.build_years):
        for b in target.bins_for_year(year):
            for res, tg in t_grids.items():
                out_path = target.h3_path(year, res, b)
                if out_path.exists() and not args.force:
                    skipped += 1
                    continue
                n = len(tg)
                refl = {band: np.full(n, np.nan, dtype=np.float32) for band in BANDS}
                vf = np.zeros(n, dtype=np.float32)
                nobs = np.zeros(n, dtype=np.int32)
                observed = np.zeros(n, dtype=bool)
                filled = np.zeros(n, dtype=bool)
                found = []
                for k, src in enumerate(sources):
                    path = src.h3_path(year, res, b)
                    if not path.exists():
                        continue
                    meta, s_refl, sup = load_composite(str(path))
                    t_rows, s_rows = maps[res][k]
                    if len(sup["observed"]) != len(s_grids[k][res]):
                        raise RuntimeError(f"{path}: cell count does not match "
                                           f"the {src.slug} grid")
                    found.append(src.slug)
                    # Overlap with cells already filled: must agree.
                    dup = filled[t_rows]
                    if dup.any():
                        tr, sr = t_rows[dup], s_rows[dup]
                        inner = np.abs(vf[tr] - sup["valid_fraction"][sr]) < 1e-6
                        tr, sr = tr[inner], sr[inner]
                        compared += len(tr)
                        obs_mismatch += int((observed[tr] != sup["observed"][sr].astype(bool)).sum())
                        d = np.zeros(len(tr), dtype=np.float32)
                        for band in BANDS:
                            x, y = refl[band][tr], s_refl[band][sr]
                            fin = np.isfinite(x) & np.isfinite(y)
                            d = np.maximum(d, np.where(fin, np.abs(x - y), 0))
                        diffs.append(d)
                    new = ~dup
                    tr, sr = t_rows[new], s_rows[new]
                    for band in BANDS:
                        refl[band][tr] = s_refl[band][sr]
                    vf[tr] = sup["valid_fraction"][sr]
                    nobs[tr] = sup["n_obs"][sr]
                    observed[tr] = sup["observed"][sr]
                    filled[tr] = True
                if not found:
                    continue
                save_composite(str(out_path), res, year, b, {
                    "refl": refl, "valid_fraction": vf, "n_obs": nobs,
                    "observed": observed,
                }, meta={"merged_from": found})
                written += 1
        print(f"  {year}: done ({written} written, {skipped} kept so far)",
              flush=True)

    d = np.concatenate(diffs) if diffs else np.zeros(0)
    med = float(np.median(d)) if d.size else 0.0
    worst = float(d.max()) if d.size else 0.0
    print(f"overlap check: {compared:,} interior cell-bins compared; "
          f"observed-flag mismatches {obs_mismatch}; band difference "
          f"median {med:.2e}, p99 {np.percentile(d, 99) if d.size else 0:.2e}, "
          f"max {worst:.2e}")
    outliers = int((d > MAX_DIFF).sum())
    print(f"outliers beyond {MAX_DIFF}: {outliers:,} "
          f"({outliers / max(d.size, 1):.4%})")
    if obs_mismatch or med > DN_STEP or outliers > MAX_OUTLIER_RATE * max(d.size, 1):
        print("overlap check FAILED", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
