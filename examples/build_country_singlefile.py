"""Out-of-core single-file GP-LOD writer — scales from a city to a continent.

DuckDB does the heavy work (simplify to several LODs, bbox, visibility, importance-tier +
Hilbert ordering) out-of-core and streams Arrow batches; pyarrow writes ONE GeoParquet-LOD
file (geo + geo_lod metadata, snappy, fixed row groups).  The rtree_scale index is built
from an on-disk leaf memmap and spliced in front of the footer — geometry AND the index are
never fully held in RAM, so a whole continent fits in one file on a 34 GB / commodity box.

Usage:
  # build from an already-pulled roads.parquet (road_class, name, geometry[GeoParquet], cx, cy)
  PYTHONPATH=. python examples/build_country_singlefile.py <name> [roads.parquet] [out.geoparquet]
  # ...or pull the region from Overture first (a REGIONS entry or "minx,miny,maxx,maxy")
  PYTHONPATH=. python examples/build_country_singlefile.py europe_core
"""
from __future__ import annotations

import datetime
import json
import os
import re
import struct
import sys
import time
import urllib.request

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from geoparquet_lod import metadata as M
from geoparquet_lod.index import framing, rtree_scale

def scale_at(z): return 559082264.0287178 / 2 ** z
S6, S10, S13, SENT = scale_at(6), scale_at(10), scale_at(13), 1e12

# Four importance tiers → a visibility cap each.  The cap is the COARSEST scale a class
# survives to; coarser views (larger denominator) drop everything below their cap, so a
# continent overview decodes only motorways+trunks, a country view adds primaries, etc.
TIER = [
    (SENT, {"motorway", "trunk"}),                  # visible at every scale incl. continent
    (S6,   {"primary"}),                            # appears past z6
    (S10,  {"secondary", "tertiary"}),              # appears past z10
]                                                   # everything else → S13 (appears past z13)

# Geometric LODs: (column, tolerance°, [min_scale, max_scale)).  Ranges tile the scale axis;
# the reader picks the column whose range contains S, falling back to full `geometry` below S13.
GLEVELS = [
    ("geometry_z6",  0.0060,  S6,  SENT),           # continent / country overview
    ("geometry_z10", 0.00036, S10, S6),             # regional
    ("geometry_z13", 0.00011, S13, S10),            # metro
]

RGR = 25000          # rows/row-group: ~6k groups for a continent → ~30 MB footer (open cost)
NODE = 16
REL = "2026-06-17.0"

HERE = os.path.dirname(__file__)
PUBLIC = os.path.join(HERE, "..", "gplod-loader", "demo", "public")
SCRATCH = os.environ.get("GPLOD_SCRATCH",
    "/private/tmp/claude-503/-Users-pranavsateesh-geoparquet-lod/6dd2da7a-1284-4bcb-a9fd-e5e623a9024c/scratchpad")

# Bounding boxes for one-shot Overture pulls (rectangle; grabs a little sea / neighbour).
REGIONS = {
    "switzerland": (5.9, 45.8, 10.5, 47.81),
    "germany":     (5.8, 47.2, 15.1, 55.1),
    # Western + Central Europe core: Iberia, FR, UK/IE, Benelux, DE, CH, AT, IT, CZ, PL, DK
    # + the western Balkans / a North-African coastal sliver that fall inside the rectangle.
    "europe_core": (-10.5, 35.8, 24.5, 59.0),
}


def rtree_payload_size(n, b=NODE, coord=8, scale=8):
    """Exact serialized rtree_scale payload size — deterministic from row count."""
    rec = 4 * coord + 2 * scale
    size = 24
    c = n
    while True:
        size += 8 + c * rec
        if c <= 1:
            break
        c = (c + b - 1) // b
    return size


def inq(col, vals):
    vals = sorted(vals)
    return f"{col} IN (" + ",".join("'" + v.replace("'", "''") + "'" for v in vals) + ")" if vals else "FALSE"


def vmax_case():
    """SQL CASE mapping road_class → its visibility cap (vis_max_scale)."""
    arms = " ".join(f"WHEN {inq('road_class', cls)} THEN {cap}" for cap, cls in TIER)
    return f"CASE {arms} ELSE {S13} END"


def geo_lod_dict(n, classes, blob_len):
    vc = {"min": "vis_min_scale", "max": "vis_max_scale"}
    present = lambda cls: [c for c in cls if c in classes]
    band = lambda lo, hiq, sql: {"applicable_range": {"min_scale": lo, "max_scale": hiq},
                                 "visibility_columns": vc, "predicate_sql": sql, "predicate_ast": None, "authored_in": "sql"}
    glvl = lambda col, lo, hiq, tol: {"column": col, "source_column": "geometry", "method": "douglas_peucker",
                                      "method_params": {"tolerance": tol, "unit": "degrees"},
                                      "applicable_range": {"min_scale": lo, "max_scale": hiq}}
    # selection levels, coarse→fine, cumulative (each range owns the classes visible within it)
    t0, t1, t2 = present(TIER[0][1]), present(TIER[1][1]), present(TIER[2][1])
    sel = [
        band(S6,  SENT, inq("road_class", t0)),
        band(S10, S6,   inq("road_class", t0 + t1)),
        band(S13, S10,  inq("road_class", t0 + t1 + t2)),
        band(1,   S13,  inq("road_class", classes)),
    ]
    proc_bands = [{"applicable_range": s["applicable_range"], "executed_sql": s["predicate_sql"],
                   "matched_rows": -1, "engine": "duckdb"} for s in sel]
    return {
        "version": "0.1.1", "primary_column": "geometry",
        "canonical_crs": {"authority": "EPSG", "code": 4326},
        "ordering": {"curve": "hilbert", "sort_point": "centroid", "row_group_rows": RGR},
        "geometric_levels": [glvl(c, lo, hiq, tol) for c, tol, lo, hiq in GLEVELS],
        "selection_levels": sel,
        "indexes": [{"kind": "rtree_scale", "footer_offset": blob_len, "length": blob_len,
                     "params": {"node_size": NODE, "coord_type": "float64", "scale_type": "float64", "scale_convention": "denominator"}}],
        "processing": {
            "writer": "gplod-duckdb-singlefile 0.2", "spec_version": "0.1.1",
            "written_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mode": "best_effort",
            "source": {"format": "geoparquet", "path_hint": "overture", "input_rows": int(n), "input_crs": "EPSG:4326",
                       "fingerprint": {"algorithm": "sha256", "value": "streamed-out-of-core", "scope": "canonical_geometry"}},
            "ordering_applied": {"curve": "hilbert", "sort_point": "centroid"},
            "selection_bands": proc_bands,
            "geometric_levels_built": [{"column": c} for c, *_ in GLEVELS],
            "indexes_built": [{"kind": "rtree_scale", "entries": int(n)}],
            "substitutions": [{"requested": "full fingerprint", "substituted": "skipped (streaming)", "reason": "out-of-core writer"}],
        },
    }


# --------------------------------------------------------------------------- #
# Overture pull (native geometry → GeoParquet, so it reads back as GEOMETRY).  #
# --------------------------------------------------------------------------- #
def overture_urls():
    x = urllib.request.urlopen(
        f"https://overturemaps-us-west-2.s3.amazonaws.com/?list-type=2&prefix=release/{REL}/theme=transportation/type=segment/"
    ).read().decode()
    return ["https://overturemaps-us-west-2.s3.amazonaws.com/" + k
            for k in re.findall(r"<Key>(.*?)</Key>", x) if k.endswith(".parquet")]


def pull(bbox, out):
    qminx, qminy, qmaxx, qmaxy = bbox
    con = duckdb.connect()
    con.execute("INSTALL httpfs;LOAD httpfs;INSTALL spatial;LOAD spatial;SET enable_progress_bar=true;")
    con.execute(f"SET temp_directory='{SCRATCH}/duck_pull';")
    lst = "['" + "','".join(overture_urls()) + "']"
    t = time.time()
    con.execute(f"""
      COPY (
        SELECT class AS road_class, COALESCE(names.primary,'') AS name,
               geometry,                                   -- keep native → GeoParquet on write
               ST_X(ST_Centroid(geometry)) AS cx, ST_Y(ST_Centroid(geometry)) AS cy
        FROM read_parquet({lst})
        WHERE subtype='road'
          AND bbox.xmin <= {qmaxx} AND bbox.xmax >= {qminx}
          AND bbox.ymin <= {qmaxy} AND bbox.ymax >= {qminy}
      ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)
    """)
    con.close()
    print(f"  pulled in {time.time()-t:.0f}s → {os.path.getsize(out)/1e9:.1f} GB", flush=True)


def splice_streaming(path, leaves, n, levels_above):
    """Stream the rtree_scale blob in front of the Parquet footer (no full load)."""
    with open(path, "r+b") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(size - 8)
        footer_len = struct.unpack("<i", f.read(4))[0]
        assert f.read(4) == b"PAR1"
        footer_start = size - 8 - footer_len
        f.seek(footer_start)
        footer_bytes = f.read()              # footer + len + magic (small)
        f.seek(footer_start)
        f.truncate()
        wrote = rtree_scale.serialize_streaming(f, leaves, n, levels_above, NODE)
        f.write(footer_bytes)
    return wrote


def build(roads, out):
    con = duckdb.connect()
    con.execute("LOAD spatial;")
    con.execute(f"SET temp_directory='{SCRATCH}/duck_build';")
    con.execute("SET memory_limit='20GB';")
    con.execute("SET preserve_insertion_order=true;")
    n = con.execute(f"SELECT count(*) FROM read_parquet('{roads}')").fetchone()[0]
    classes = [r[0] for r in con.execute(
        f"SELECT DISTINCT road_class FROM read_parquet('{roads}') WHERE road_class IS NOT NULL").fetchall()]
    vmax = vmax_case()
    simp = "\n           ".join(f"ST_AsWKB(ST_Simplify(g,{tol})) AS {col}," for col, tol, *_ in GLEVELS)
    print(f"{n:,} segments · {len(classes)} classes · {len(GLEVELS)+1} LODs · RGR={RGR:,}", flush=True)

    t = time.time()
    # --- Pass A: importance-tier + Hilbert order, carrying ONLY the full geometry. -------
    # Sorting the 4 simplified WKBs too would spill ~60 GB; sorting just `g` (+ attrs) keeps
    # the spill small.  Materialising the ordered result to parquet GUARANTEES the row order
    # (the tier-clustering the continent-zoom row-group pruning depends on) into pass B —
    # we never rely on a subquery's ORDER BY surviving the optimiser.
    ordered = os.path.join(SCRATCH, "ordered.parquet")
    con.execute(f"""
      COPY (
        WITH s AS (SELECT road_class, name, geometry AS g, cx, cy FROM read_parquet('{roads}')),
             ext AS (SELECT {{'min_x':min(cx),'min_y':min(cy),'max_x':max(cx),'max_y':max(cy)}}::BOX_2D b FROM s)
        SELECT g AS geometry, road_class, name FROM s, ext
        ORDER BY {vmax} DESC, ST_Hilbert(g, ext.b)
      ) TO '{ordered}' (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {RGR})
    """)
    print(f"  pass A: tier+Hilbert ordered ({time.time()-t:.0f}s, {os.path.getsize(ordered)/1e9:.1f} GB)", flush=True)

    # --- Pass B: stream the ordered rows (no sort), build LODs + bbox + visibility. -------
    q = f"""
    SELECT ST_AsWKB(g) AS geometry,
           {simp}
           road_class, name,
           {{'xmin':ST_XMin(g),'ymin':ST_YMin(g),'xmax':ST_XMax(g),'ymax':ST_YMax(g)}} AS bbox,
           1.0::DOUBLE AS vis_min_scale,
           {vmax}::DOUBLE AS vis_max_scale
    FROM (SELECT geometry AS g, road_class, name FROM read_parquet('{ordered}'))
    """
    blob_len = framing.HEADER_SIZE + rtree_payload_size(n)
    geo = M.build_geo("geometry", "EPSG:4326", "bbox", [c for c, *_ in GLEVELS])
    glod = geo_lod_dict(n, classes, blob_len)

    # On-disk leaf array for the index — (n,6) f8, never in RAM (7 GB at 150M rows).
    os.makedirs(SCRATCH, exist_ok=True)
    mm_path = os.path.join(SCRATCH, "leaves.f64")
    leaves = np.memmap(mm_path, dtype=np.float64, mode="w+", shape=(n, 6))

    reader = con.execute(q).fetch_record_batch(RGR)
    schema = reader.schema.with_metadata({b"geo": json.dumps(geo).encode(), b"geo_lod": json.dumps(glod).encode()})
    w = pq.ParquetWriter(out, schema, compression="snappy")
    done = 0
    for batch in reader:
        k = batch.num_rows
        w.write_table(pa.Table.from_batches([batch], schema=schema), row_group_size=RGR)
        bb = batch.column("bbox")
        leaves[done:done + k, 0] = bb.field("xmin").to_numpy(zero_copy_only=False)
        leaves[done:done + k, 1] = bb.field("ymin").to_numpy(zero_copy_only=False)
        leaves[done:done + k, 2] = bb.field("xmax").to_numpy(zero_copy_only=False)
        leaves[done:done + k, 3] = bb.field("ymax").to_numpy(zero_copy_only=False)
        leaves[done:done + k, 4] = batch.column("vis_min_scale").to_numpy(zero_copy_only=False)
        leaves[done:done + k, 5] = batch.column("vis_max_scale").to_numpy(zero_copy_only=False)
        done += k
        if done % 500000 < RGR:
            print(f"  written {done:,}/{n:,} ({time.time()-t:.0f}s)", flush=True)
    w.close()
    assert done == n, f"wrote {done} rows, expected {n}"
    leaves.flush()
    print(f"  parquet body done ({done:,} rows · {time.time()-t:.0f}s); building index…", flush=True)

    above = rtree_scale.build_levels_above(leaves, n, NODE)     # parent levels (small, in RAM)
    wrote = splice_streaming(out, leaves, n, above)
    assert wrote == blob_len, f"index blob {wrote} != predicted {blob_len}"
    del leaves
    os.remove(mm_path)
    con.close()
    try:
        os.remove(ordered)
    except OSError:
        pass

    sz = os.path.getsize(out)
    print(f"\nWrote {out}  ({n:,} rows · {sz/1e9:.2f} GB · single file · {time.time()-t:.0f}s)", flush=True)
    return out


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "switzerland"
    roads = sys.argv[2] if len(sys.argv) > 2 else f"/tmp/{name}_roads.parquet"
    out = sys.argv[3] if len(sys.argv) > 3 else os.path.join(PUBLIC, f"{name}.geoparquet")
    if not os.path.exists(roads):
        bbox = REGIONS.get(name)
        if bbox is None and "," in name:
            bbox = tuple(float(x) for x in name.split(","))
        if bbox is None:
            sys.exit(f"no roads file '{roads}' and no REGIONS/bbox for '{name}'")
        print(f"pulling {name} {bbox} from Overture…", flush=True)
        pull(bbox, roads)
    build(roads, out)
