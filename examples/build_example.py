"""End-to-end demo: build a GP-LOD file, inspect the receipt, query it three ways.

Run:  PYTHONPATH=. python examples/build_example.py
"""
from __future__ import annotations

import json
import tempfile

import numpy as np
import shapely

from geoparquet_lod import GPLODReader, validate_file, write


def synth_network(n=2000, seed=1):
    import geopandas as gpd
    rng = np.random.default_rng(seed)
    x0 = rng.uniform(8.50, 8.80, n)
    y0 = rng.uniform(47.45, 47.60, n)

    def line(i):
        k = int(rng.integers(6, 16))
        xs = x0[i] + np.cumsum(rng.normal(0, 0.0015, k))
        ys = y0[i] + np.cumsum(rng.normal(0, 0.0015, k))
        return shapely.LineString(np.column_stack([xs, ys]))

    typ = rng.choice(["highway.motorway", "highway.primary", "residential", "service"],
                     n, p=[0.05, 0.15, 0.45, 0.35])
    element = rng.choice(["edge", "node"], n, p=[0.7, 0.3])
    return gpd.GeoDataFrame({"type": typ, "element": element},
                            geometry=[line(i) for i in range(n)], crs="EPSG:4326")


CONFIG = {
    "output": {"canonical_crs": "EPSG:4326", "simplification_crs": "EPSG:2056",
               "row_group_rows": 500, "bbox_column": "bbox"},
    "ordering": {"curve": "hilbert", "sort_point": "centroid"},
    "selection_bands": [
        {"range": {"min_scale": 100000, "max_scale": 1e12}, "authored_in": "sql",
         "sql": "type IN ('highway.motorway','highway.primary')"},
        {"range": {"min_scale": 10000, "max_scale": 100000}, "authored_in": "ast",
         "ast": {"op": "in", "column": "element", "values": ["edge", "node"]}},
        {"range": {"min_scale": 1, "max_scale": 10000}, "authored_in": "sql", "sql": "TRUE"},
    ],
    "geometric_levels": [
        {"column": "geometry_s40", "range": {"min_scale": 100000, "max_scale": 1e12},
         "method": "douglas_peucker", "method_params": {"tolerance": 40.0}},
    ],
    "indexes": [{"kind": "rtree_scale", "params": {"node_size": 16}}],
    "mode": "strict",
}


def main():
    gdf = synth_network()
    out = tempfile.mktemp(suffix=".gplod.parquet")
    res = write(gdf, CONFIG, out)
    print(f"\nBuilt {res.path}  ({res.n_rows} rows)")

    print("\n--- processing receipt ---")
    print(json.dumps(res.receipt, indent=2)[:1400], "...")

    print("\n--- validation (W11) ---")
    print(json.dumps(validate_file(out)["checks"], indent=2))

    r = GPLODReader(out)
    print("\n--- vanilla GeoParquet read (superset) ---")
    full = r.read_full()
    print(f"unaware reader sees {len(full)} full-resolution features")

    print("\n--- partial reads by scale (viewport = whole extent) ---")
    vp = (8.50, 47.45, 8.80, 47.60)
    for s, label in [(5e11, "city / far out"), (50000, "town"), (5000, "street")]:
        rows = r.select_rows(vp, s, use_index=True)
        col = r.geom_column_for_scale(s)
        print(f"  scale 1:{int(s):>13,}  [{label:13}] -> {len(rows):5} features  via column '{col}'")

    print("\n--- index parity (rtree_scale descent == brute force) ---")
    for s in (5e11, 50000, 5000):
        a = sorted(r.select_rows(vp, s, use_index=True).tolist())
        b = sorted(r.select_rows(vp, s, use_index=False).tolist())
        print(f"  scale 1:{int(s):>13,}  match={a == b}")


if __name__ == "__main__":
    main()
