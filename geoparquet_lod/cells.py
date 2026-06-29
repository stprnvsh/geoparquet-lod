"""DGGS cell-id encoders (S2, H3, Geohash) — a multi-engine registry (§7.4-style).

A **system** is a discrete global grid (s2 / h3 / geohash); an **engine** is a tested
implementation.  Each engine encodes representative lon/lat points to a ``uint64`` cell id at a
chosen resolution.  Shared by the ordering curves (job 1) and the DGGS cell columns (job 2).

Engines register only if their library imports, mirroring `geometric.py`: a missing engine is
simply unavailable (§8.4).  Pure-pip Python engines are the zero-build defaults (h3-py wraps
Uber's C library; s2sphere is pure-Python S2; python-geohash is the reference); the Rust crate
engines (h3o / s2 / geohash) register as optional accelerators when the native extension is built.
"""
from __future__ import annotations

import numpy as np

# system -> {engine: (description, fn(lon, lat, resolution|None) -> uint64 ndarray)}
_CELLS: dict[str, dict[str, tuple[str, "callable"]]] = {}

# Per-system finest / default resolution when none is given (used for ordering sort keys).
FINEST = {"s2": 30, "h3": 15, "geohash": None}  # geohash uint64 is already full 64-bit precision


def _register(system: str, engine: str, desc: str, fn) -> None:
    _CELLS.setdefault(system, {})[engine] = (desc, fn)


# ---- Geohash (python-geohash, MIT) — 64-bit interleaved geohash -----------------------------
try:
    import geohash as _gh

    def _geohash_py(lon, lat, resolution):
        out = np.empty(len(lon), dtype=np.uint64)
        for i in range(len(lon)):
            out[i] = np.uint64(_gh.encode_uint64(float(lat[i]), float(lon[i])))
        return out

    _register("geohash", "python-geohash", "python-geohash (MIT)", _geohash_py)
except ImportError:  # pragma: no cover
    pass

# ---- S2 (s2sphere, pure-Python, Apache-2.0) ------------------------------------------------
try:
    import s2sphere as _s2

    def _s2_py(lon, lat, resolution):
        lvl = FINEST["s2"] if resolution is None else int(resolution)
        out = np.empty(len(lon), dtype=np.uint64)
        for i in range(len(lon)):
            cid = _s2.CellId.from_lat_lng(_s2.LatLng.from_degrees(float(lat[i]), float(lon[i])))
            if lvl < 30:
                cid = cid.parent(lvl)
            out[i] = np.uint64(cid.id())
        return out

    _register("s2", "s2sphere", "s2sphere (pure-Python, Apache-2.0)", _s2_py)
except ImportError:  # pragma: no cover
    pass

# ---- H3 (h3-py → Uber H3 C library, Apache-2.0) --------------------------------------------
try:
    from h3 import latlng_to_cell as _h3_ll, str_to_int as _h3_int

    def _h3_py(lon, lat, resolution):
        res = FINEST["h3"] if resolution is None else int(resolution)
        out = np.empty(len(lon), dtype=np.uint64)
        for i in range(len(lon)):
            out[i] = np.uint64(_h3_int(_h3_ll(float(lat[i]), float(lon[i]), res)))
        return out

    _register("h3", "h3", "h3-py / Uber H3 C lib (Apache-2.0)", _h3_py)
except ImportError:  # pragma: no cover
    pass

# ---- optional Rust accelerators (registered if the native extension is built) ---------------
try:
    from . import _simplify_rs as _rs  # the native crate also hosts cell encoders

    if hasattr(_rs, "h3_cells"):
        _register("h3", "h3o", "rust h3o (BSD-3)",
                  lambda lon, lat, r: np.asarray(_rs.h3_cells(np.ascontiguousarray(lon, float),
                                                              np.ascontiguousarray(lat, float),
                                                              FINEST["h3"] if r is None else int(r)), dtype=np.uint64))
    if hasattr(_rs, "s2_cells"):
        _register("s2", "s2", "rust s2 (Apache-2.0)",
                  lambda lon, lat, r: np.asarray(_rs.s2_cells(np.ascontiguousarray(lon, float),
                                                              np.ascontiguousarray(lat, float),
                                                              FINEST["s2"] if r is None else int(r)), dtype=np.uint64))
    if hasattr(_rs, "geohash_cells"):
        _register("geohash", "geohash-rs", "rust geohash (MIT)",
                  lambda lon, lat, r: np.asarray(_rs.geohash_cells(np.ascontiguousarray(lon, float),
                                                                   np.ascontiguousarray(lat, float)), dtype=np.uint64))
except ImportError:  # pragma: no cover
    pass


def systems() -> list[str]:
    return sorted(_CELLS)


def engines_for(system: str) -> list[str]:
    return list(_CELLS.get(system, {}))


def available() -> dict[str, list[str]]:
    return {s: list(e) for s, e in sorted(_CELLS.items())}


def encode(system: str, lon: np.ndarray, lat: np.ndarray, resolution=None, engine: str | None = None):
    """Encode lon/lat to uint64 cell ids for `system` at `resolution` (None = finest)."""
    if system not in _CELLS:
        raise KeyError(f"no DGGS engine for system {system!r}; available: {systems()}")
    engines = _CELLS[system]
    eng = engine or next(iter(engines))
    if eng not in engines:
        raise KeyError(f"system {system!r} has no engine {eng!r}; available: {list(engines)}")
    desc, fn = engines[eng]
    return fn(lon, lat, resolution), eng, desc
