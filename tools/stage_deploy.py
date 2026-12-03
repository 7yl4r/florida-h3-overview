"""Stage the viewer and a GitHub Pages-sized data bundle.

The viewer shows the whole record only, so the deploy bundle carries:

* the derived res-7 overview (trend, season fit, record means and
  variability, detected break) that every map layer is drawn from,
* the whole-record per-cell index series (res-7, one shard per region) that a
  cell's biography reads, and
* a catalog regenerated against the staged tree.

Year products and the imported demo stay local: the viewer no longer reads
them.  The derived manifest is copied with its ``regions`` list emptied, since
the res-8 detail shards are not hosted on GitHub Pages (~1 GB cap).

Usage::

    PYTHONPATH=src python tools/stage_deploy.py \
        --campaign campaigns/florida-south.json --out dist
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import shutil
from pathlib import Path

from florida_h3.campaign import Campaign
from florida_h3.catalog import verify_catalog, write_catalog

VIEWER = Path("viewer/florida.html")


def _load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, sort_keys=True, separators=(",", ":"))
        fh.write("\n")


def _copy_bundle(src_dir: Path, entry: dict, dest_dir: Path) -> None:
    src = src_dir / entry["file"]
    if not src.exists():
        raise SystemExit(f"stage: missing bundle {src}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest_dir / entry["file"])


def manifest_years(campaign: Campaign) -> str:
    years = _load_json(campaign.derived_dir / "manifest.json").get("years") or []
    return f"{years[0]}-{years[-1]}" if years else "?"


def stage(campaign: Campaign, out: Path) -> dict:
    data = out / "data" / "florida"
    if data.exists():
        shutil.rmtree(data)

    # Viewer at the site root.
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(VIEWER, out / "florida.html")
    (out / ".nojekyll").write_text("", encoding="utf-8")

    # Derived overview layer only (region shards stay local).
    derived_dir = campaign.derived_dir
    if not (derived_dir / "manifest.json").exists():
        raise SystemExit("stage: no derived layers yet (run make finalize first)")
    manifest = _load_json(derived_dir / "manifest.json")
    overview = manifest.get("overview")
    if not overview:
        raise SystemExit("stage: derived manifest has no overview bundle")
    dest = data / "product" / "derived"
    _copy_bundle(derived_dir, overview, dest)
    manifest["regions"] = []
    manifest["files"] = [overview]
    _write_json(dest / "manifest.json", manifest)

    # Whole-record per-cell series, which the cell biography reads.
    series_src = derived_dir / "series"
    series = 0
    if (series_src / "manifest.json").exists():
        manifest = _load_json(series_src / "manifest.json")
        dest = data / "product" / "derived" / "series"
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(series_src / "manifest.json", dest / "manifest.json")
        for item in manifest.get("regions", []):
            shutil.copy2(series_src / item["file"], dest / item["file"])
        series = len(manifest.get("regions", []))
    else:
        print("stage: no whole-record series yet (run make finalize first); "
              "cell biographies will show summary fields only")

    # Regenerate the catalog against the staged tree so its hashes and byte
    # counts describe what the site actually serves.
    staged = dataclasses.replace(campaign, root=out.resolve())
    catalog = write_catalog(staged)
    errors = verify_catalog(staged)
    if errors:
        for error in errors:
            print(f"stage: ! {error}")
        raise SystemExit(f"stage: {len(errors)} validation error(s)")

    total = sum(p.stat().st_size for p in data.rglob("*") if p.is_file())
    total += (out / "florida.html").stat().st_size
    print(f"stage: whole record {manifest_years(campaign)}, "
          f"series shards={series}, bundle={total / 1e6:.0f} MB")
    return catalog


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--campaign", default="campaigns/florida-south.json")
    ap.add_argument("--out", default="dist",
                    help="staging directory (default: %(default)s)")
    args = ap.parse_args(argv)
    campaign = Campaign.load(args.campaign)
    stage(campaign, Path(args.out).resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
