"""Spatial ordering (format §4.2, writer §W4.2) — a multi-engine curve registry.

Rows are sorted by a per-row integer key so row-group bbox statistics are tight and pruning is
effective.  Ordering is transparent to correctness — it only affects pruning quality (§4.2).

A **curve** is a named ordering (hilbert / z|morton / geohash / s2 / h3 / none); an **engine** is
a tested implementation.  Hilbert and Morton ship a dependency-free numpy engine (the default);
geohash/s2/h3 sort by a DGGS cell id (`cells.py`) and S2's id is itself Hilbert-ordered on the
sphere.  Native Rust engines register as optional accelerators.  Same default-first, fail-loud /
substitute model as `geometric.py` (§8.4).
"""
from __future__ import annotations

import numpy as np
import shapely

from . import cells

_HILBERT_BITS = 16  # 2^16 grid per axis


def _representative_points(geoms: np.ndarray, sort_point: str) -> tuple[np.ndarray, np.ndarray]:
    """Reduce each geometry to one (x, y) per the declared ``sort_point`` (§4.2)."""
    if sort_point == "centroid":
        cents = shapely.centroid(geoms)
        return shapely.get_x(cents), shapely.get_y(cents)
    if sort_point == "bbox_min":
        xmin, ymin, _, _ = shapely.bounds(geoms).T
        return xmin, ymin
    if sort_point == "first_vertex":
        pts = shapely.get_point(shapely.force_2d(geoms), 0)
        bad = shapely.is_missing(pts)
        if bad.any():
            rep = shapely.point_on_surface(geoms[bad])
            pts = pts.copy()
            pts[bad] = rep
        return shapely.get_x(pts), shapely.get_y(pts)
    raise ValueError(f"unknown sort_point: {sort_point!r}")


def _to_grid(vals: np.ndarray, bits: int) -> np.ndarray:
    lo, hi = float(np.nanmin(vals)), float(np.nanmax(vals))
    n = (1 << bits) - 1
    if hi <= lo:
        return np.zeros(len(vals), dtype=np.int64)
    return np.clip(np.floor((vals - lo) / (hi - lo) * n), 0, n).astype(np.int64)


def hilbert_d(x: np.ndarray, y: np.ndarray, bits: int = _HILBERT_BITS) -> np.ndarray:
    """Vectorised Hilbert distance for integer grid coords in ``[0, 2**bits)`` (xy2d)."""
    x = x.astype(np.int64).copy()
    y = y.astype(np.int64).copy()
    d = np.zeros(len(x), dtype=np.int64)
    s = 1 << (bits - 1)
    while s > 0:
        rx = ((x & s) > 0).astype(np.int64)
        ry = ((y & s) > 0).astype(np.int64)
        d += (s * s) * ((3 * rx) ^ ry)
        m = ry == 0
        flip = m & (rx == 1)
        x[flip] = (s - 1) - x[flip]
        y[flip] = (s - 1) - y[flip]
        xt = x[m].copy()
        x[m] = y[m]
        y[m] = xt
        s >>= 1
    return d


def _morton_d(x: np.ndarray, y: np.ndarray, bits: int = _HILBERT_BITS) -> np.ndarray:
    d = np.zeros(len(x), dtype=np.int64)
    for b in range(bits):
        d |= ((x >> b) & 1) << (2 * b)
        d |= ((y >> b) & 1) << (2 * b + 1)
    return d


# ---------------------------------------------------------------- curve registry
_CURVES: dict[str, dict[str, tuple[str, "callable"]]] = {}


def _register(curve: str, engine: str, desc: str, fn) -> None:
    _CURVES.setdefault(curve, {})[engine] = (desc, fn)


def _hilbert_numpy(geoms, sort_point, params):
    xs, ys = _representative_points(geoms, sort_point)
    return hilbert_d(_to_grid(xs, _HILBERT_BITS), _to_grid(ys, _HILBERT_BITS))


def _morton_numpy(geoms, sort_point, params):
    xs, ys = _representative_points(geoms, sort_point)
    return _morton_d(_to_grid(xs, _HILBERT_BITS), _to_grid(ys, _HILBERT_BITS))


_register("hilbert", "numpy", "numpy (vectorised xy2d)", _hilbert_numpy)
_register("z", "numpy", "numpy (bit-interleave)", _morton_numpy)


def _dggs_curve(system):
    def fn(geoms, sort_point, params):
        xs, ys = _representative_points(geoms, sort_point)  # (lon, lat) for EPSG:4326
        ids, _eng, _desc = cells.encode(system, xs, ys, params.get("resolution"), params.get("engine"))
        return ids.astype(np.uint64)
    return fn


for _sys in ("geohash", "s2", "h3"):
    for _eng in cells.engines_for(_sys):
        _register(_sys, _eng, f"cells:{_sys}/{_eng}", _dggs_curve(_sys))

# Optional native Hilbert/Morton accelerators.
try:
    from . import _simplify_rs as _rs
    if hasattr(_rs, "hilbert_keys"):
        def _hilbert_rust(geoms, sort_point, params):
            xs, ys = _representative_points(geoms, sort_point)
            return np.asarray(_rs.hilbert_keys(_to_grid(xs, _HILBERT_BITS).astype(np.uint32),
                                               _to_grid(ys, _HILBERT_BITS).astype(np.uint32), _HILBERT_BITS),
                              dtype=np.uint64)
        _register("hilbert", "rust", "rust fast_hilbert/lindel (MIT)", _hilbert_rust)
    if hasattr(_rs, "morton_keys"):
        def _morton_rust(geoms, sort_point, params):
            xs, ys = _representative_points(geoms, sort_point)
            return np.asarray(_rs.morton_keys(_to_grid(xs, _HILBERT_BITS).astype(np.uint32),
                                              _to_grid(ys, _HILBERT_BITS).astype(np.uint32)), dtype=np.uint64)
        _register("z", "rust", "rust lindel (MIT)", _morton_rust)
except ImportError:  # pragma: no cover
    pass

_ALIASES = {"morton": "z"}  # z ⇄ morton


def available_curves() -> list[str]:
    return sorted(set(_CURVES) | set(_ALIASES) | {"none"})


def curve_engines(curve: str) -> list[str]:
    return list(_CURVES.get(_ALIASES.get(curve, curve), {}))


def ordering_key(geoms: np.ndarray, curve: str, sort_point: str, *, engine: str | None = None,
                 params: dict | None = None) -> np.ndarray:
    """Per-row integer ordering key for the configured curve/engine (§4.2)."""
    if curve == "none":
        return np.arange(len(geoms), dtype=np.int64)
    curve = _ALIASES.get(curve, curve)
    if curve not in _CURVES:
        raise NotImplementedError(f"ordering curve {curve!r} not available; try {available_curves()}")
    engines = _CURVES[curve]
    eng = engine or next(iter(engines))
    if eng not in engines:
        raise NotImplementedError(f"curve {curve!r} has no engine {eng!r}; available: {list(engines)}")
    return engines[eng][1](geoms, sort_point, params or {})


def order_indices(geoms: np.ndarray, curve: str, sort_point: str, *, engine: str | None = None,
                  params: dict | None = None) -> np.ndarray:
    """Stable argsort of rows by the ordering key (§4.2)."""
    keys = ordering_key(geoms, curve, sort_point, engine=engine, params=params)
    return np.argsort(keys, kind="stable")
