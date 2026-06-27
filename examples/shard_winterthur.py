"""Split winterthur into a 2x2 grid of GP-LOD shards + a minimal STAC-style catalog,
to exercise the multi-shard router.  Each shard is its own GP-LOD file with its own
rtree_scale (the planet-scale model: sharded files + catalog routing, spec §7.4.1).

Run:  PYTHONPATH=. python examples/shard_winterthur.py
"""
from __future__ import annotations

import json
import os

import geopandas as gpd
import numpy as np

IN = "/Users/pranavsateesh/Downloads/winterthur.geoparquet"
OUT_DIR = "/Users/pranavsateesh/Downloads/winterthur_shards"


def scale_at(z):
    return 559082264.0287178 / 2 ** z


S10, S13, SENTINEL = scale_at(10), scale_at(13), 1e12
HIGH = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "tunnel"}
MEDIUM = {"primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link"}
LOW = {"residential", "living_street", "unclassified"}


def bucket(types):
    hi, md, lo = [], [], []
    for t in types:
        suf = t.split(".")[-1]
        if t.startswith("railway.") or suf in HIGH:
            hi.append(t)
        if suf in MEDIUM:
            md.append(t)
        if suf in LOW:
            lo.append(t)
    return sorted(set(hi)), sorted(set(md)), sorted(set(lo))


def in_list(col, vals):
    return f"{col} IN (" + ", ".join("'" + v.replace("'", "''") + "'" for v in vals) + ")"


def config_for(types):
    hi, md, lo = bucket(types)
    everything = sorted(set(hi) | set(md) | set(lo))
    hi_md = sorted(set(hi) | set(md))
    return {
        "output": {"canonical_crs": "EPSG:4326", "simplification_crs": "EPSG:2056",
                   "row_group_rows": 8000, "bbox_column": "bbox", "compression": "snappy"},
        "ordering": {"curve": "hilbert", "sort_point": "centroid"},
        "selection_bands": [
            {"range": {"min_scale": S10, "max_scale": SENTINEL}, "authored_in": "sql", "sql": in_list("type", hi)},
            {"range": {"min_scale": S13, "max_scale": S10}, "authored_in": "sql", "sql": in_list("type", hi_md)},
            {"range": {"min_scale": 1, "max_scale": S13}, "authored_in": "sql", "sql": in_list("type", everything)},
        ],
        "geometric_levels": [
            {"column": "geometry_z10", "range": {"min_scale": S10, "max_scale": SENTINEL},
             "method": "douglas_peucker", "method_params": {"tolerance": 25.0}},
            {"column": "geometry_z13", "range": {"min_scale": S13, "max_scale": S10},
             "method": "douglas_peucker", "method_params": {"tolerance": 8.0}},
        ],
        "indexes": [{"kind": "rtree_scale", "params": {"node_size": 16}}],
        "mode": "strict",
    }


def main():
    from geoparquet_lod import write
    os.makedirs(OUT_DIR, exist_ok=True)
    gdf = gpd.read_parquet(IN)
    cx = gdf.geometry.centroid.x.values
    cy = gdf.geometry.centroid.y.values
    mx, my = float(np.median(cx)), float(np.median(cy))

    quadrants = {
        "sw": (cx < mx) & (cy < my), "se": (cx >= mx) & (cy < my),
        "nw": (cx < mx) & (cy >= my), "ne": (cx >= mx) & (cy >= my),
    }
    catalog = {"type": "FeatureCollection", "stac_version": "1.0.0", "features": []}
    for name, mask in quadrants.items():
        sub = gdf[mask].reset_index(drop=True)
        path = f"{OUT_DIR}/winterthur_{name}.geoparquet"
        write(sub, config_for(sorted(sub["type"].dropna().unique())), path)
        minx, miny, maxx, maxy = map(float, sub.total_bounds)
        catalog["features"].append({
            "type": "Feature", "id": f"winterthur-{name}",
            "bbox": [minx, miny, maxx, maxy],
            "assets": {"data": {"href": f"winterthur_{name}.geoparquet",
                                "type": "application/geoparquet", "roles": ["data"]}},
            "properties": {"rows": len(sub)},
        })
        print(f"  shard {name}: {len(sub):5} rows  bbox=[{minx:.3f},{miny:.3f},{maxx:.3f},{maxy:.3f}]")

    with open(f"{OUT_DIR}/catalog.json", "w") as fh:
        json.dump(catalog, fh, indent=2)
    print(f"wrote {OUT_DIR}/catalog.json  ({len(catalog['features'])} shards)")


if __name__ == "__main__":
    main()
