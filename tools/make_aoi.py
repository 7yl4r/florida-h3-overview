#!/usr/bin/env python3
"""Build the Florida-south campaign AOI from a public boundary source.

The AOI is deliberately a polygon, not a bounding box:

    southern Florida land, south of 28.2 degrees north (this takes in all of
    Tampa Bay on the west coast; on the east coast it falls between
    Melbourne and Cocoa)
  + a 20 statute-mile (32.2 km) offshore buffer around that coastline,
    Keys and Dry Tortugas included
  all clipped at the northern boundary.

The buffer is computed in Florida Albers (EPSG:3086).  At 20 miles it stays
well inside U.S. waters (the Bahamas and Cuba are 45+ miles away), so no EEZ
clip is needed; that is also what keeps the AOI out of the far Gulf.

Input is the Census 2024 1:500k state boundary.  It is not committed; the
generated campaign AOI is.

Usage:

    curl -LO https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_500k.zip
    unzip cb_2024_us_state_500k.zip -d /tmp/flh3
    python tools/make_aoi.py \
        --florida-shp /tmp/flh3/cb_2024_us_state_500k.shp \
        --out campaigns/florida-south.geojson
"""

from __future__ import annotations

import argparse
import json
from datetime import date

from pyproj import Geod, Transformer
from shapely.geometry import box, mapping, shape
from shapely.ops import transform, unary_union
from shapely.validation import make_valid


NORTHERN_BOUNDARY = 28.2
OFFSHORE_MILES = 20
OFFSHORE_BUFFER_M = OFFSHORE_MILES * 1609.344
SIMPLIFY_DEG = 0.002       # ~200 m; far below a res-7/8 hexagon


def _read_florida(shp_path: str):
    import shapefile

    reader = shapefile.Reader(shp_path)
    for i, rec in enumerate(reader.records()):
        if rec["STUSPS"] == "FL":
            return shape(reader.shape(i).__geo_interface__)
    raise SystemExit(f"no Florida feature in {shp_path}")


def _geodesic_km2(geom) -> float:
    area, _ = Geod(ellps="WGS84").geometry_area_perimeter(geom)
    return abs(area) / 1e6


def build_aoi(florida, boundary: float = NORTHERN_BOUNDARY,
              buffer_m: float = OFFSHORE_BUFFER_M) -> tuple:
    south = box(-180.0, 0.0, -60.0, boundary)
    to_albers = Transformer.from_crs("EPSG:4326", "EPSG:3086", always_xy=True)
    to_wgs84 = Transformer.from_crs("EPSG:3086", "EPSG:4326", always_xy=True)

    land = make_valid(florida.intersection(south)).buffer(0)
    land_albers = transform(to_albers.transform, land)
    offshore = transform(to_wgs84.transform, land_albers.buffer(buffer_m))

    aoi = unary_union([land, offshore])
    aoi = make_valid(aoi.intersection(south)).buffer(0)
    aoi = aoi.simplify(SIMPLIFY_DEG, preserve_topology=True)
    if not aoi.is_valid:
        aoi = make_valid(aoi)
    return aoi, land


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--florida-shp", required=True)
    ap.add_argument("--out", default="campaigns/florida-south.geojson")
    ap.add_argument("--boundary", type=float, default=NORTHERN_BOUNDARY)
    ap.add_argument("--offshore-miles", type=float, default=OFFSHORE_MILES)
    args = ap.parse_args()

    florida = _read_florida(args.florida_shp)
    aoi, land = build_aoi(florida, args.boundary,
                          args.offshore_miles * 1609.344)

    feature = {
        "type": "Feature",
        "properties": {
            "name": "Southern Florida and coastal waters",
            "description": (
                f"Florida land south of {args.boundary} N plus a "
                f"{args.offshore_miles:g} statute-mile offshore buffer."
            ),
            "boundary_lat": args.boundary,
            "offshore_buffer_mi": args.offshore_miles,
            "area_km2": round(_geodesic_km2(aoi), 2),
            "land_area_km2": round(_geodesic_km2(land), 2),
            "sources": [
                "U.S. Census Bureau 2024 cartographic boundary, 1:500,000",
            ],
            "generated": date.today().isoformat(),
        },
        "geometry": mapping(aoi),
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "features": [feature]}, fh,
                  sort_keys=True, separators=(",", ":"))
        fh.write("\n")

    print(f"wrote {args.out}")
    print(f"  AOI area      {_geodesic_km2(aoi):>12,.1f} km2")
    print(f"  land          {_geodesic_km2(land):>12,.1f} km2")
    print(f"  bounds        {tuple(round(v, 4) for v in aoi.bounds)}")
    print(f"  geometry      {aoi.geom_type}"
          + (f" ({len(aoi.geoms)} parts)" if hasattr(aoi, "geoms") else ""))


if __name__ == "__main__":
    main()
