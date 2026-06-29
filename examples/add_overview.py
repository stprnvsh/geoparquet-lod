"""Add a coarse *overview* geometric LOD (major classes only) to a GP-LOD file — OUT-OF-CORE.

Thin CLI over `geoparquet_lod.soa.add_overview_level`.  The overview column carries simplified
geometry for only the most important classes (motorway/trunk by default) and an empty LineString
for everything else, so a continental zoom-out fetches + decodes ~10x less.  Streams row groups
(bounded memory, any file size) and re-splices the existing index.

Usage:
  PYTHONPATH=. python examples/add_overview.py <file.geoparquet> [out.geoparquet] \
      [--source geometry_z6] [--class road_class] [--keep motorway,trunk] \
      [--tol 0.01] [--min-zoom 5]
"""
from __future__ import annotations

import argparse
import os
import time

from geoparquet_lod.soa import add_overview_level

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("out", nargs="?", default=None)
    ap.add_argument("--column", default="geometry_z4")
    ap.add_argument("--source", default="geometry_z6")
    ap.add_argument("--class", dest="class_column", default="road_class")
    ap.add_argument("--keep", default="motorway,trunk")
    ap.add_argument("--tol", type=float, default=0.01)
    ap.add_argument("--min-zoom", type=float, default=5.0)
    a = ap.parse_args()

    t = time.time()
    res = add_overview_level(
        a.path, a.out, new_column=a.column, source_column=a.source, class_column=a.class_column,
        keep_classes=tuple(a.keep.split(",")), tolerance=a.tol, min_zoom=a.min_zoom,
        progress=lambda d, n: print(f"  {d:,}/{n:,} ({time.time()-t:.0f}s)", flush=True))
    sz = os.path.getsize(res["out"]) / 1e9
    print(f"\nWrote {res['out']}  ({sz:.1f} GB · {time.time()-t:.0f}s)")
    print(f"  overview '{res['column']}': kept {res['kept']:,}/{res['rows']:,} rows "
          f"({100*res['kept']/res['rows']:.1f}%) · {res['vertices']:,} vertices · "
          f"applies at scale ≥ {res['min_scale']:,.0f}")
