"""Promote the real winterthur.geoparquet into a GP-LOD file encoding the app's
cumulative road-category zoom logic, using the geoparquet_lod reference writer.

Road categories (high/medium/low) map to scale bands; selection is *cumulative*:
  High   (zoom <10): high only
  Medium (<13):      medium + high
  Low/VLow (>=13):   low + medium + high  (all roads)
Connection/junction geometry (lane2lane, edge2edge, ...) is in no category -> never drawn.

Run:  PYTHONPATH=. python examples/winterthur_build.py
"""
from __future__ import annotations

import json

import geopandas as gpd

from geoparquet_lod import GPLODReader, validate_file, write

# GP-LOD files use the standard GeoParquet extension; LOD-ness is detected from the
# `geo_lod` metadata key, not the filename (the "_lod" basename is just a human hint).
IN = "/Users/pranavsateesh/Downloads/winterthur.geoparquet"
OUT = "/Users/pranavsateesh/Downloads/winterthur_lod.geoparquet"

# Web-Mercator zoom -> scale denominator (WMTS GoogleMapsCompatible, base 559082264 @ z0).
def scale_at(z: int) -> float:
    return 559082264.0287178 / (2 ** z)

S10 = scale_at(10)   # High/Medium boundary  (~546k)
S13 = scale_at(13)   # Medium/Low boundary   (~68k)
SENTINEL = 1e12      # coarsest band's exclusive outer edge (§4.7)

# Category rules (matched against the suffix after the last '.', plus railway.* = high).
HIGH = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "tunnel"}
MEDIUM = {"primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link"}
LOW = {"residential", "living_street", "unclassified"}


def bucket(distinct_types: list[str]):
    high, medium, low = [], [], []
    for t in distinct_types:
        suf = t.split(".")[-1]
        if t.startswith("railway.") or suf in HIGH:
            high.append(t)
        if suf in MEDIUM:
            medium.append(t)
        if suf in LOW:
            low.append(t)
    return sorted(set(high)), sorted(set(medium)), sorted(set(low))


def in_list(col: str, values: list[str]) -> str:
    vals = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
    return f"{col} IN ({vals})"


def main():
    gdf = gpd.read_parquet(IN)
    types = sorted(gdf["type"].dropna().unique().tolist())
    high, medium, low = bucket(types)
    print("HIGH  :", high)
    print("MEDIUM:", medium)
    print("LOW   :", low)

    everything = sorted(set(high) | set(medium) | set(low))
    high_medium = sorted(set(high) | set(medium))

    config = {
        "output": {
            "primary_column": "geometry", "canonical_crs": "EPSG:4326",
            "simplification_crs": "EPSG:2056",  # CH1903+/LV95, metres
            "row_group_rows": 20000, "bbox_column": "bbox",
            "compression": "snappy",  # pure-Rust codec so the full-WASM reader can decode it
        },
        "ordering": {"curve": "hilbert", "sort_point": "centroid"},
        # Cumulative selection bands (coarsest -> finest); coarsest max = sentinel (§4.7).
        "selection_bands": [
            {"range": {"min_scale": S10, "max_scale": SENTINEL}, "authored_in": "sql",
             "sql": in_list("type", high)},                     # High only
            {"range": {"min_scale": S13, "max_scale": S10}, "authored_in": "sql",
             "sql": in_list("type", high_medium)},              # Medium + High
            {"range": {"min_scale": 1, "max_scale": S13}, "authored_in": "sql",
             "sql": in_list("type", everything)},               # all roads
        ],
        # Geometric LOD: simplify in metres at coarse zooms (high roads only matter there).
        "geometric_levels": [
            {"column": "geometry_z10", "range": {"min_scale": S10, "max_scale": SENTINEL},
             "method": "douglas_peucker", "method_params": {"tolerance": 25.0}},
            {"column": "geometry_z13", "range": {"min_scale": S13, "max_scale": S10},
             "method": "douglas_peucker", "method_params": {"tolerance": 8.0}},
        ],
        "indexes": [{"kind": "rtree_scale", "params": {"node_size": 16}}],
        "mode": "strict",
    }

    res = write(gdf, config, OUT)
    print(f"\nWrote {OUT}  ({res.n_rows} rows)")
    print("band edges:  S10 = 1:%.0f   S13 = 1:%.0f" % (S10, S13))

    print("\n--- validation (W11) ---")
    print(json.dumps(validate_file(OUT)["checks"], indent=2))

    print("\n--- features drawn per zoom level (whole extent) ---")
    r = GPLODReader(OUT)
    bbox = tuple(gdf.total_bounds)
    for z, label in [(6, "High  (zoom<10)"), (11, "Medium(<13)"), (14, "Low   (<15)"), (16, "VLow  (>=15)")]:
        s = scale_at(z)
        rows = r.select_rows(bbox, s, use_index=True)
        col = r.geom_column_for_scale(s)
        print(f"  zoom {z:>2} 1:{int(s):>10,}  [{label}] -> {len(rows):5} / {res.n_rows} roads drawn  (geom='{col}')")

    print("\n--- receipt: matched rows per band ---")
    for b in res.receipt["selection_bands"]:
        rng = b["applicable_range"]
        print(f"  [1:{int(rng['min_scale']):>12,}, 1:{int(rng['max_scale']):>13,})  matched={b['matched_rows']:5}")


if __name__ == "__main__":
    main()
