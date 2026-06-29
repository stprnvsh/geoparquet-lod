"""Add GeoArrow struct-of-arrays (SoA) columns to an existing GP-LOD file — OUT-OF-CORE.

Thin CLI over `geoparquet_lod.soa.add_soa_columns`, which streams row groups (bounded memory,
any file size) and re-splices the existing index blobs.  This is the columnar-module way: never
load the whole table.

Usage:  PYTHONPATH=. python examples/add_soa.py <file.geoparquet> [out.geoparquet]
"""
from __future__ import annotations

import os
import sys
import time

from geoparquet_lod.soa import add_soa_columns

if __name__ == "__main__":
    path = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else None
    t = time.time()
    res = add_soa_columns(path, out, progress=lambda d, n: print(f"  {d:,}/{n:,} ({time.time()-t:.0f}s)", flush=True))
    print(f"\nWrote {res}  ({os.path.getsize(res)/1e9:.1f} GB · {time.time()-t:.0f}s)", flush=True)
