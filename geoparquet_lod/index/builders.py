"""Index-kind builder registry (§7.4).

`framing.KIND_CODES` is already the index-kind registry; this module supplies the *builders*.
A **kind** is a named index structure; an **engine** is a tested implementation.  Each builder
takes per-row boxes (and, for scale-fused kinds, per-row scale spans) and returns an embeddable
payload + descriptor params.  Same default-first / fail-loud-or-substitute model as the
simplification backends (§8.4).

Engines:
  rtree_scale   numpy  — the project's scale-fused packed R-tree (flagship, read by the WASM reader)
  hilbert_rtree geo-index — flatbush-format packed Hilbert R-tree (FlatGeobuf/flatbush bytes)
  kdtree        geo-index — packed kd-tree over centroids (flatbush family)
  grid          numpy  — uniform CSR grid (conservative box filter)
  quadtree / hilbert_range — RESERVED kind codes with no builder yet (strict fails loud, §8.4)

NOTE: only `rtree_scale` is understood by the in-browser WASM reader today; the geo-index kinds
embed the de-facto flatbush layout (so a flatbush-aware reader can use them), and `grid` is a
reference builder.  Adding a new kind to the WASM reader is tracked separately (§7.4).
"""
from __future__ import annotations

import struct

import numpy as np

from . import framing, rtree_scale

_BUILDERS: dict[str, dict[str, tuple[str, "callable"]]] = {}
_RESERVED = {"quadtree", "hilbert_range"}  # declared kind codes, no builder yet


def _register(kind: str, engine: str, desc: str, fn) -> None:
    _BUILDERS.setdefault(kind, {})[engine] = (desc, fn)


def _centroids(bounds: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return (bounds[:, 0] + bounds[:, 2]) * 0.5, (bounds[:, 1] + bounds[:, 3]) * 0.5


# ---- rtree_scale (numpy, scale-fused) — the flagship -----------------------------------------
def _rtree_scale(bounds, scales, params):
    if scales is None:
        raise ValueError("rtree_scale requires per-row scale spans")
    node_size = int(params.get("node_size", 16))
    payload, p = rtree_scale.build_payload(bounds, scales, node_size=node_size)
    return payload, p, len(bounds)


_register("rtree_scale", "numpy", "gplod scale-fused packed R-tree", _rtree_scale)

# ---- geo-index: packed Hilbert R-tree + kd-tree (flatbush bytes) ----------------------------
try:
    from geoindex_rs import rtree as _gir
    from geoindex_rs import kdtree as _gik

    def _hilbert_rtree(bounds, scales, params):
        n = len(bounds)
        node_size = int(params.get("node_size", 16))
        b = _gir.RTreeBuilder(num_items=n, node_size=node_size)
        b.add(np.ascontiguousarray(bounds[:, 0]), np.ascontiguousarray(bounds[:, 1]),
              np.ascontiguousarray(bounds[:, 2]), np.ascontiguousarray(bounds[:, 3]))
        payload = bytes(b.finish("hilbert"))
        return payload, {"node_size": node_size, "format": "flatbush", "coord_type": "float64"}, n

    def _kdtree(bounds, scales, params):
        n = len(bounds)
        node_size = int(params.get("node_size", 16))
        cx, cy = _centroids(bounds)
        b = _gik.KDTreeBuilder(num_items=n, node_size=node_size)
        b.add(np.ascontiguousarray(cx), np.ascontiguousarray(cy))
        payload = bytes(b.finish())
        return payload, {"node_size": node_size, "format": "kdbush", "indexes": "centroid"}, n

    _register("hilbert_rtree", "geo-index", "geo-index flatbush packed Hilbert R-tree (MIT/Apache)", _hilbert_rtree)
    _register("kdtree", "geo-index", "geo-index packed kd-tree over centroids (MIT/Apache)", _kdtree)
except ImportError:  # pragma: no cover
    pass

# ---- grid (numpy, uniform CSR grid — conservative box filter) -------------------------------
_GRID_HEAD = "<4dII"  # minx,miny,maxx,maxy, nx, ny


def _cell_idx(v, lo, hi, n):
    return np.clip(((v - lo) / (hi - lo + 1e-300) * n).astype(np.int64), 0, n - 1)


def _grid_build(bounds, scales, params):
    n = len(bounds)
    nx = int(params.get("nx", 64))
    ny = int(params.get("ny", 64))
    minx, miny = float(bounds[:, 0].min()), float(bounds[:, 1].min())
    maxx, maxy = float(bounds[:, 2].max()), float(bounds[:, 3].max())
    gx0 = _cell_idx(bounds[:, 0], minx, maxx, nx); gx1 = _cell_idx(bounds[:, 2], minx, maxx, nx)
    gy0 = _cell_idx(bounds[:, 1], miny, maxy, ny); gy1 = _cell_idx(bounds[:, 3], miny, maxy, ny)
    cells = [[] for _ in range(nx * ny)]
    for i in range(n):  # a row maps to every cell its bbox overlaps (conservative)
        for gx in range(gx0[i], gx1[i] + 1):
            base = gx * ny
            for gy in range(gy0[i], gy1[i] + 1):
                cells[base + gy].append(i)
    offsets = np.zeros(nx * ny + 1, dtype=np.uint64)
    flat: list[int] = []
    for c in range(nx * ny):
        flat.extend(cells[c])
        offsets[c + 1] = len(flat)
    payload = (struct.pack(_GRID_HEAD, minx, miny, maxx, maxy, nx, ny)
               + offsets.tobytes() + np.asarray(flat, dtype=np.uint32).tobytes())
    return payload, {"nx": nx, "ny": ny, "format": "csr_grid"}, n


_register("grid", "numpy", "gplod uniform CSR grid (conservative)", _grid_build)


# ---------------------------------------------------------------- public API
def available() -> dict[str, list[str]]:
    out = {k: list(e) for k, e in sorted(_BUILDERS.items())}
    for k in _RESERVED:
        out.setdefault(k, [])
    return out


def has_builder(kind: str) -> bool:
    return kind in _BUILDERS


def build(kind: str, bounds: np.ndarray, scales, params: dict, *, engine: str | None = None):
    """Build an index payload.  Returns (framed_blob, descriptor_params, entries, engine)."""
    if kind not in _BUILDERS:
        raise framing.KindError(kind) if hasattr(framing, "KindError") else KeyError(
            f"no builder for index kind {kind!r}; available: {sorted(_BUILDERS)} (reserved: {sorted(_RESERVED)})")
    engines = _BUILDERS[kind]
    eng = engine or params.get("engine") or next(iter(engines))
    if eng not in engines:
        raise KeyError(f"index kind {kind!r} has no engine {eng!r}; available: {list(engines)}")
    desc, fn = engines[eng]
    payload, dparams, entries = fn(bounds, scales, params)
    dparams = {**dparams, "engine": eng, "backend": desc}
    return framing.make_blob(kind, payload), dparams, entries, eng


# ---------------------------------------------------------------- query (for validation/tests)
def query(kind: str, payload: bytes, box, scale: float | None = None) -> list[int]:
    """Query a built index for rows overlapping `box` (payload = the raw, unframed index bytes)."""
    qx0, qy0, qx1, qy1 = box
    if kind == "hilbert_rtree":  # geo-index search() accepts the raw flatbush buffer directly
        return sorted(int(i) for i in np.asarray(_gir.search(payload, qx0, qy0, qx1, qy1)))
    if kind == "kdtree":
        return sorted(int(i) for i in np.asarray(_gik.range(payload, qx0, qy0, qx1, qy1)))
    if kind == "grid":
        minx, miny, maxx, maxy, nx, ny = struct.unpack(_GRID_HEAD, payload[:40])
        noff = nx * ny + 1
        off = np.frombuffer(payload, np.uint64, noff, 40)
        rowids = np.frombuffer(payload, np.uint32, offset=40 + noff * 8)
        cx = lambda v, lo, hi, n: min(max(int((v - lo) / (hi - lo + 1e-300) * n), 0), n - 1)
        gx0, gx1 = cx(qx0, minx, maxx, nx), cx(qx1, minx, maxx, nx)
        gy0, gy1 = cx(qy0, miny, maxy, ny), cx(qy1, miny, maxy, ny)
        out: set[int] = set()
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                c = gx * ny + gy
                out.update(int(r) for r in rowids[off[c]:off[c + 1]])
        return sorted(out)
    raise NotImplementedError(f"no query for kind {kind!r}")
