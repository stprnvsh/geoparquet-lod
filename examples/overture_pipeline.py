"""Pull a whole country's Overture roads, shard them into a GP-LOD collection + STAC catalog.

Usage:  PYTHONPATH=. python examples/overture_pipeline.py <country>
        country ∈ {switzerland, germany, ...}

Geometry is decoded PER SHARD (not all at once), so it scales to large countries without
holding every geometry in RAM. Output: gplod-loader/demo/public/<prefix>_shards/.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request

import duckdb
import geopandas as gpd
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import shapely

from geoparquet_lod import write

REL = "2026-06-17.0"
HERE = os.path.dirname(__file__)
PUBLIC = os.path.join(HERE, "..", "gplod-loader", "demo", "public")

COUNTRIES = {
    "switzerland": dict(bbox=(5.9, 45.8, 10.5, 47.81), prefix="ch", cell=0.5),
    "germany":     dict(bbox=(5.8, 47.2, 15.1, 55.1),  prefix="de", cell=0.7),
    "france":      dict(bbox=(-5.2, 41.3, 9.6, 51.1),  prefix="fr", cell=0.7),
    "austria":     dict(bbox=(9.5, 46.3, 17.2, 49.1),  prefix="at", cell=0.5),
}

def scale_at(z): return 559082264.0287178 / 2 ** z
S10, S13, SENT = scale_at(10), scale_at(13), 1e12
HIGH = {"motorway", "trunk", "primary"}
MED = HIGH | {"secondary", "tertiary"}
MIN_ROWS = 800


def overture_urls():
    x = urllib.request.urlopen(
        f"https://overturemaps-us-west-2.s3.amazonaws.com/?list-type=2&prefix=release/{REL}/theme=transportation/type=segment/"
    ).read().decode()
    return ["https://overturemaps-us-west-2.s3.amazonaws.com/" + k
            for k in re.findall(r"<Key>(.*?)</Key>", x) if k.endswith(".parquet")]


def pull(bbox, out):
    qminx, qminy, qmaxx, qmaxy = bbox
    con = duckdb.connect()
    con.execute("INSTALL httpfs;LOAD httpfs;INSTALL spatial;LOAD spatial;SET enable_progress_bar=false;")
    lst = "['" + "','".join(overture_urls()) + "']"
    t = time.time()
    con.execute(f"""
      COPY (
        SELECT class AS road_class, COALESCE(names.primary,'') AS name,
               ST_AsWKB(geometry) AS geometry,
               ST_X(ST_Centroid(geometry)) AS cx, ST_Y(ST_Centroid(geometry)) AS cy
        FROM read_parquet({lst})
        WHERE subtype='road'
          AND bbox.xmin <= {qmaxx} AND bbox.xmax >= {qminx}
          AND bbox.ymin <= {qmaxy} AND bbox.ymax >= {qminy}
      ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)
    """)
    con.close()
    print(f"  pulled in {time.time()-t:.0f}s", flush=True)


def config_for(classes, n):
    hi = [c for c in classes if c in HIGH]
    md = [c for c in classes if c in MED]
    inq = lambda v: "road_class IN (" + ",".join("'" + c.replace("'", "''") + "'" for c in v) + ")" if v else "FALSE"
    return {
        "output": {"canonical_crs": "EPSG:4326", "simplification_crs": "EPSG:3857",
                   "row_group_rows": max(2000, n // 100), "compression": "snappy"},
        "ordering": {"curve": "hilbert", "sort_point": "centroid"},
        "selection_bands": [
            {"range": {"min_scale": S10, "max_scale": SENT}, "authored_in": "sql", "sql": inq(hi)},
            {"range": {"min_scale": S13, "max_scale": S10}, "authored_in": "sql", "sql": inq(md)},
            {"range": {"min_scale": 1, "max_scale": S13}, "authored_in": "sql", "sql": inq(classes)},
        ],
        "geometric_levels": [
            {"column": "geometry_z10", "range": {"min_scale": S10, "max_scale": SENT},
             "method": "douglas_peucker", "method_params": {"tolerance": 40.0}},
            {"column": "geometry_z13", "range": {"min_scale": S13, "max_scale": S10},
             "method": "douglas_peucker", "method_params": {"tolerance": 12.0}},
        ],
        "indexes": [{"kind": "rtree_scale", "params": {"node_size": 16}}],
        "mode": "strict",
    }


def main(country):
    spec = COUNTRIES[country]
    roads = f"/tmp/{country}_roads.parquet"
    out_dir = os.path.join(PUBLIC, f"{spec['prefix']}_shards")
    os.makedirs(out_dir, exist_ok=True)
    if not os.path.exists(roads):
        print(f"pulling {country} roads from Overture…", flush=True)
        pull(spec["bbox"], roads)

    t = pq.read_table(roads)
    rc = t.column("road_class").to_numpy(zero_copy_only=False)
    name = t.column("name").to_numpy(zero_copy_only=False)
    cx = t.column("cx").to_numpy(zero_copy_only=False)
    cy = t.column("cy").to_numpy(zero_copy_only=False)
    # keep encoded + chunked; decode per shard. (Don't combine_chunks — a country's WKB
    # column can exceed 2 GB and overflow arrow's int32 binary offsets.)
    wkb = t.column("geometry")
    n = len(rc)
    cell = spec["cell"]
    print(f"{country}: {n:,} segments · grid {cell}°", flush=True)

    cellid = np.floor(cx / cell).astype(np.int64) * 100000 + np.floor(cy / cell).astype(np.int64)
    order = np.argsort(cellid, kind="stable")
    groups = np.split(order, np.where(np.diff(cellid[order]))[0] + 1)
    groups.sort(key=lambda g: -len(g))

    catalog = {"type": "FeatureCollection", "stac_version": "1.0.0", "features": []}
    total = built = 0
    t0 = time.time()
    for g in groups:
        if len(g) < MIN_ROWS:
            continue
        idx = pa.array(g)
        geom = shapely.from_wkb(wkb.take(idx).to_numpy(zero_copy_only=False))  # decode just this shard
        sub = gpd.GeoDataFrame({"road_class": rc[g], "name": name[g]}, geometry=geom, crs="EPSG:4326")
        classes = sorted(set(rc[g].tolist()))
        sid = f"{spec['prefix']}_{int(np.floor(cx[g[0]]/cell))}_{int(np.floor(cy[g[0]]/cell))}"
        path = os.path.join(out_dir, f"{sid}.geoparquet")
        try:
            write(sub, config_for(classes, len(g)), path, validate=False)
        except Exception as e:
            print(f"  {sid} ({len(g)}) FAILED: {e}", flush=True)
            continue
        minx, miny, maxx, maxy = map(float, sub.total_bounds)
        sz = os.path.getsize(path)
        total += sz; built += 1
        catalog["features"].append({
            "type": "Feature", "id": sid, "bbox": [minx, miny, maxx, maxy],
            "assets": {"data": {"href": f"{spec['prefix']}_shards/{sid}.geoparquet", "type": "application/geoparquet", "roles": ["data"]}},
            "properties": {"rows": int(len(g))},
        })
        catalog["total_bytes"] = total
        catalog["total_rows"] = sum(f["properties"]["rows"] for f in catalog["features"])
        json.dump(catalog, open(os.path.join(out_dir, "catalog.json"), "w"))
        if built % 10 == 0 or len(g) > 50000:
            print(f"  {built} shards · {total/1e6:.0f} MB · {time.time()-t0:.0f}s  (last {sid}: {len(g):,} rows)", flush=True)

    json.dump(catalog, open(os.path.join(out_dir, "catalog.json"), "w"), indent=2)
    print(f"\nDONE {country}: {built} shards · {total/1e6:.0f} MB · {n:,} segments · {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "switzerland")
