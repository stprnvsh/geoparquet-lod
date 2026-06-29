"""Pre-tessellated polygon meshes — M7: `tess_mesh` footer-external blob (kind_code 17, §7.4).

Bakes triangle index buffers so a renderer can upload polygon fills to the GPU without running
earcut on the client.  Per feature: a vertex buffer + **feature-local** triangle indices (the
shape deck.gl `SimpleMeshLayer` ingests).  Tessellation uses **mapbox_earcut** — the same earcut
algorithm deck.gl runs internally — so a fallback to `SolidPolygonLayer` (which always re-earcuts)
produces identical triangles, no visual diff.

Self-identifying `GPLD` blob before the footer; an unaware reader ignores it and renders from the
WKB primary.  Only built for (Multi)Polygon geometry (else `NotPolygonal`).  **Agreement
invariant** (tested): the tessellated area of each feature equals its polygon area.
"""
from __future__ import annotations

import struct

import mapbox_earcut as _earcut
import numpy as np

from .index import framing

_HEAD = "<QQQ"  # n_features, total_vertices, total_triangle_indices


class NotPolygonal(ValueError):
    """tess_mesh requires (Multi)Polygon geometry."""


def _poly_mesh(poly) -> tuple[np.ndarray, np.ndarray]:
    rings = [np.asarray(poly.exterior.coords)[:-1]] + [np.asarray(r.coords)[:-1] for r in poly.interiors]
    rings = [r for r in rings if len(r) >= 3]
    if not rings:
        return np.zeros((0, 2)), np.zeros(0, np.uint32)
    verts = np.ascontiguousarray(np.concatenate(rings), dtype=np.float64)
    ring_ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
    tris = np.asarray(_earcut.triangulate_float64(verts, ring_ends), dtype=np.uint32)
    return verts, tris


def _geom_mesh(geom) -> tuple[np.ndarray, np.ndarray]:
    gt = geom.geom_type
    if gt == "Polygon":
        return _poly_mesh(geom)
    if gt == "MultiPolygon":
        vs, ts, base = [], [], 0
        for p in geom.geoms:
            v, t = _poly_mesh(p)
            vs.append(v); ts.append(t + base); base += len(v)
        return (np.concatenate(vs) if vs else np.zeros((0, 2)),
                np.concatenate(ts) if ts else np.zeros(0, np.uint32))
    raise NotPolygonal(gt)


def build(geoms: np.ndarray) -> tuple[bytes, dict]:
    """Build the framed `tess_mesh` blob for a (Multi)Polygon array.  Returns (blob, descriptor)."""
    n = len(geoms)
    if n and geoms[0].geom_type not in ("Polygon", "MultiPolygon"):
        raise NotPolygonal(geoms[0].geom_type)
    vert_off = np.zeros(n + 1, dtype=np.uint32)
    tri_off = np.zeros(n + 1, dtype=np.uint32)
    all_v: list[np.ndarray] = []
    all_t: list[np.ndarray] = []
    for i, g in enumerate(geoms):
        v, t = _geom_mesh(g)
        all_v.append(v); all_t.append(t)
        vert_off[i + 1] = vert_off[i] + len(v)
        tri_off[i + 1] = tri_off[i] + len(t)
    verts = np.concatenate(all_v) if all_v else np.zeros((0, 2))
    tris = np.concatenate(all_t) if all_t else np.zeros(0, np.uint32)

    payload = bytearray(struct.pack(_HEAD, n, len(verts), len(tris)))
    payload += vert_off.tobytes() + tri_off.tobytes()
    payload += np.ascontiguousarray(verts, dtype=np.float64).tobytes()   # interleaved x,y positions
    payload += tris.tobytes()
    desc = {"kind": "tess_mesh", "encoding": "earcut_triangles", "engine": "mapbox_earcut",
            "features": int(n), "vertices": int(len(verts)), "triangles": int(len(tris) // 3),
            "deckgl_target": "SimpleMeshLayer"}
    return framing.make_blob("tess_mesh", bytes(payload)), desc


def decode(payload: bytes):
    """Parse a `tess_mesh` payload → list of per-feature (positions (V,2), indices (3T,)) meshes."""
    n, nv, nt = struct.unpack_from(_HEAD, payload, 0)
    off = struct.calcsize(_HEAD)
    vert_off = np.frombuffer(payload, np.uint32, n + 1, off); off += (n + 1) * 4
    tri_off = np.frombuffer(payload, np.uint32, n + 1, off); off += (n + 1) * 4
    verts = np.frombuffer(payload, np.float64, nv * 2, off).reshape(-1, 2); off += nv * 16
    tris = np.frombuffer(payload, np.uint32, nt, off)
    out = []
    for i in range(n):
        v = verts[vert_off[i]:vert_off[i + 1]]
        t = tris[tri_off[i]:tri_off[i + 1]]   # feature-local indices
        out.append((v, t))
    return out
