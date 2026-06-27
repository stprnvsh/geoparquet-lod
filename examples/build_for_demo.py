"""Turn ANY vector file into a GP-LOD file for the browser demo.

Step 1 of the end-to-end example: load a (large) source file, bake the GP-LOD
multi-scale structure, and write a snappy-compressed GeoParquet-LOD file into the
demo's public/ folder so the WASM loader can read it.

Usage:
  PYTHONPATH=. python examples/build_for_demo.py [INPUT] [OUTPUT]

Defaults: INPUT = ~/Downloads/winterthur.geoparquet,
          OUTPUT = gplod-loader/demo/public/data.geoparquet

Road networks (a `type` column with highway.*/railway.* values) get the cumulative
high/medium/low zoom logic.  Any other dataset gets geometric-LOD simplification with a
single always-visible band, so the demo still shows level-of-detail by zoom.
"""
from __future__ import annotations

import os
import sys

import geopandas as gpd

from geoparquet_lod import write, validate_file

HERE = os.path.dirname(__file__)
DEFAULT_IN = "/Users/pranavsateesh/Downloads/winterthur.geoparquet"
DEFAULT_OUT = os.path.join(HERE, "..", "gplod-loader", "demo", "public", "data.geoparquet")

SENTINEL = 1e12
def scale_at(z): return 559082264.0287178 / 2 ** z
S10, S13 = scale_at(10), scale_at(13)

HIGH = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "tunnel"}
MEDIUM = {"primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link"}
LOW = {"residential", "living_street", "unclassified"}


def _load(path):
    if path.endswith((".parquet", ".geoparquet")):
        return gpd.read_parquet(path)
    return gpd.read_file(path)


def _is_road_network(gdf):
    if "type" not in gdf.columns:
        return False
    vals = set(map(str, gdf["type"].dropna().unique()))
    return any(v.startswith(("highway.", "railway.")) for v in vals)


def _in_list(col, vals):
    return f"{col} IN (" + ", ".join("'" + v.replace("'", "''") + "'" for v in vals) + ")"


def _road_config(types):
    def bucket(s):
        hi, md, lo = [], [], []
        for t in types:
            suf = t.split(".")[-1]
            if t.startswith("railway.") or suf in HIGH: hi.append(t)
            if suf in MEDIUM: md.append(t)
            if suf in LOW: lo.append(t)
        return sorted(set(hi)), sorted(set(md)), sorted(set(lo))
    hi, md, lo = bucket(types)
    everything = sorted(set(hi) | set(md) | set(lo))
    hi_md = sorted(set(hi) | set(md))
    return {
        # Small row groups => each is a tight Hilbert/spatial cluster, so the streaming
        # reader's per-row-group bbox pruning + per-column fetch becomes fine-grained
        # viewport fetching (arrow2 fetches column chunks per surviving row group).
        "output": {"canonical_crs": "EPSG:4326", "simplification_crs": "EPSG:3857",
                   "row_group_rows": 2000, "compression": "snappy"},
        "ordering": {"curve": "hilbert", "sort_point": "centroid"},
        "selection_bands": [
            {"range": {"min_scale": S10, "max_scale": SENTINEL}, "authored_in": "sql", "sql": _in_list("type", hi)},
            {"range": {"min_scale": S13, "max_scale": S10}, "authored_in": "sql", "sql": _in_list("type", hi_md)},
            {"range": {"min_scale": 1, "max_scale": S13}, "authored_in": "sql", "sql": _in_list("type", everything)},
        ],
        "geometric_levels": [
            {"column": "geometry_z10", "range": {"min_scale": S10, "max_scale": SENTINEL},
             "method": "douglas_peucker", "method_params": {"tolerance": 40.0}},
            {"column": "geometry_z13", "range": {"min_scale": S13, "max_scale": S10},
             "method": "douglas_peucker", "method_params": {"tolerance": 12.0}},
        ],
        "indexes": [{"kind": "rtree_scale", "params": {"node_size": 16}}],
        "mode": "strict",
    }


def _generic_config(geom_type):
    # All features visible; geometric LOD by zoom (lines/polygons only).
    levels = []
    if geom_type in ("LineString", "MultiLineString", "Polygon", "MultiPolygon"):
        levels = [
            {"column": "geometry_z10", "range": {"min_scale": S10, "max_scale": SENTINEL},
             "method": "douglas_peucker", "method_params": {"tolerance": 100.0}},
            {"column": "geometry_z13", "range": {"min_scale": S13, "max_scale": S10},
             "method": "douglas_peucker", "method_params": {"tolerance": 25.0}},
        ]
    return {
        "output": {"canonical_crs": "EPSG:4326", "simplification_crs": "EPSG:3857",
                   "row_group_rows": 20000, "compression": "snappy"},
        "ordering": {"curve": "hilbert", "sort_point": "centroid"},
        "selection_bands": [{"range": {"min_scale": 1, "max_scale": SENTINEL}, "authored_in": "sql", "sql": "TRUE"}],
        "geometric_levels": levels,
        "indexes": [{"kind": "rtree_scale", "params": {"node_size": 16}}],
        "mode": "strict",
    }


def main():
    inp = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_IN
    out = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUT
    out = os.path.abspath(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    print(f"Loading {inp} …")
    gdf = _load(inp)
    geom_type = gdf.geometry.geom_type.mode().iat[0]
    print(f"  {len(gdf):,} features · {geom_type} · CRS {gdf.crs.to_epsg() if gdf.crs else '?'}")

    if _is_road_network(gdf):
        cfg = _road_config(sorted(gdf["type"].dropna().unique()))
        print("  detected a road network → cumulative high/medium/low zoom bands")
    else:
        cfg = _generic_config(geom_type)
        print("  generic dataset → geometric-LOD by zoom, all features visible")

    # Scale row groups to the dataset: ~100 small Hilbert-clustered groups so the streaming
    # reader's per-row-group viewport pruning stays fine-grained without a bloated footer.
    cfg["output"]["row_group_rows"] = max(2000, len(gdf) // 100)
    print(f"  row groups: ~{max(1, len(gdf) // cfg['output']['row_group_rows'])} of {cfg['output']['row_group_rows']:,} rows")

    res = write(gdf, cfg, out)
    rep = validate_file(out)
    sz = os.path.getsize(out) / 1e6
    print(f"\nWrote {out}  ({res.n_rows:,} rows, {sz:.1f} MB, snappy)")
    print(f"validation: {'all checks pass ✅' if rep['ok'] else rep['failures']}")
    print("\nNext:  cd gplod-loader/demo && npm install && npm run dev")


if __name__ == "__main__":
    main()
