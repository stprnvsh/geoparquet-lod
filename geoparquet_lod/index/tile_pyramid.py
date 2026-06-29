"""Tiled delivery without leaving the file — M4: `tile_pyramid` blob (kind_code 18, §7.4).

The keystone that gives GP-LOD MVT/MLT's *tiled delivery* without abandoning the single file: a
directory mapping every `{z,x,y}` WebMercator tile to the **row groups inside this file** whose
bbox + scale span serve it.  A tile request is then a directory lookup → the partial read GP-LOD
already does (fetch those row groups' columns by byte-range) — no second copy of geometry, no
server compute.  Tile content uses the M0 scale↔zoom binding: tile `z` ⇒ `scale_at_zoom(z)`.

Stores **row-group indices** (not byte ranges), so the reader resolves byte ranges from the
Parquet footer it already reads — the directory survives the index-blob splice unchanged.  Built
at write time from per-row-group bbox/scale (no post-write step).  Self-identifying `GPLD` blob;
an unaware reader ignores it.
"""
from __future__ import annotations

import math
import struct

import numpy as np

from . import framing
from ..mapping import scale_at_zoom

_HEAD = "<IIii"  # n_row_groups, n_entries, minzoom, maxzoom


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """WebMercator XYZ tile → (west, south, east, north) lon/lat (EPSG:4326)."""
    n = 2.0 ** z
    w = x / n * 360.0 - 180.0
    e = (x + 1) / n * 360.0 - 180.0
    north = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    return (w, south, e, north)


def _tile_x(lon: float, z: int) -> int:
    return int((lon + 180.0) / 360.0 * (2 ** z))


def _tile_y(lat: float, z: int) -> int:
    lat = max(min(lat, 85.0511), -85.0511)
    r = math.radians(lat)
    return int((1.0 - math.asinh(math.tan(r)) / math.pi) / 2.0 * (2 ** z))


def build(per_rg: np.ndarray, extent: list[float], *, minzoom: int, maxzoom: int,
          max_entries: int = 200_000) -> tuple[bytes, dict]:
    """Build the framed `tile_pyramid` blob.

    `per_rg` is an (R,6) array of [minx,miny,maxx,maxy, min_scale, max_scale] per row group.
    `extent` = [w,s,e,n].  Returns (blob, descriptor).  Caps total entries (logs the cap in the
    descriptor) so a huge zoom range can't explode the directory.
    """
    w, s, e, n = extent
    entries: list[tuple[int, int, int, np.ndarray]] = []
    capped_at = None
    for z in range(minzoom, maxzoom + 1):
        scale = scale_at_zoom(z)
        live = np.where((per_rg[:, 4] <= scale) & (scale < per_rg[:, 5]))[0]   # scale-relevant RGs
        if len(live) == 0:
            continue
        x0, x1 = _tile_x(w, z), _tile_x(e, z)
        y0, y1 = _tile_y(n, z), _tile_y(s, z)              # note: y grows southward
        for tx in range(x0, x1 + 1):
            for ty in range(y0, y1 + 1):
                tw, ts, te, tn = tile_bounds(z, tx, ty)
                b = per_rg[live]
                hit = live[~((b[:, 2] < tw) | (b[:, 0] > te) | (b[:, 3] < ts) | (b[:, 1] > tn))]
                if len(hit):
                    entries.append((z, tx, ty, hit.astype(np.uint32)))
                if len(entries) >= max_entries:
                    capped_at = z
                    break
            if capped_at is not None:
                break
        if capped_at is not None:
            break

    payload = bytearray(struct.pack(_HEAD, len(per_rg), len(entries), minzoom,
                                    capped_at - 1 if capped_at is not None else maxzoom))
    for z, tx, ty, rgs in entries:
        payload += struct.pack("<BIIH", z, tx, ty, len(rgs)) + rgs.tobytes()
    desc = {"kind": "tile_pyramid", "scheme": "xyz", "minzoom": minzoom,
            "maxzoom": (capped_at - 1 if capped_at is not None else maxzoom),
            "entries": len(entries), "row_groups": int(len(per_rg)),
            "capped": capped_at is not None}
    return framing.make_blob("tile_pyramid", bytes(payload)), desc


def query(payload: bytes, z: int, x: int, y: int) -> list[int]:
    """Row-group indices serving tile `{z,x,y}` ([] if the tile holds no data)."""
    _, n_entries, _, _ = struct.unpack_from(_HEAD, payload, 0)
    off = struct.calcsize(_HEAD)
    for _ in range(n_entries):
        ez, ex, ey, cnt = struct.unpack_from("<BIIH", payload, off); off += 11
        if ez == z and ex == x and ey == y:
            return np.frombuffer(payload, np.uint32, cnt, off).tolist()
        off += cnt * 4
    return []
