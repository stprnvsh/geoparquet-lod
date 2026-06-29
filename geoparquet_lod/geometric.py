"""Geometric LOD — simplification backends (§5, §W5).

Backends satisfy the contract: given a geometry array and params, return a same-length,
same-order array of simplifications (§5.3).  ``method`` is informational to readers — output
is plain geometry.  A **method** is a named algorithm; a **backend/engine** is a tested
implementation of it.  Several engines may implement one method and the caller chooses with an
``engine`` (via the kwarg or ``method_params["engine"]``); the writer records which was used.
We reuse tested reference implementations, never hand-rolled (except Zhao–Saalfeld, for which no
permissive tested implementation exists anywhere):

  method            engines (default first)
  douglas_peucker   geos (shapely) · psimpl (C++) · rust (geo crate)
  visvalingam[_whyatt]  simplification (rust geo wheel) · rust (geo crate)
  reumann_witkam    psimpl (C++)
  opheim            psimpl (C++)
  lang              psimpl (C++)
  zhao_saalfeld     cpp (clean-room sleeve, AutoCarto-13 1997)

Native engines live in compiled extensions: ``_simplify`` (psimpl + sleeve, C++/pybind11) and
``_simplify_rs`` (geo crate, Rust/pyo3).  An engine whose library is unavailable is simply not
registered, so ``generalize`` fails loud in strict mode and substitutes in best_effort —
exactly the §8.4 backend-availability model.  Build: ``geoparquet_lod/_csrc/build.sh`` (C++) and
``geoparquet_lod/_rs/build.sh`` (Rust), or ``pip install .`` (both, via setup.py).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely


class MissingBackendError(RuntimeError):
    """A requested method/engine is unavailable (§8.4)."""


@dataclass
class GeneralizeResult:
    geoms: np.ndarray
    method: str
    backend: str
    tolerance_crs_units: float
    input_avg_vertices: float
    output_avg_vertices: float
    engine: str = ""


def _avg_vertices(geoms: np.ndarray) -> float:
    counts = shapely.get_num_coordinates(geoms)
    return float(np.mean(counts)) if len(counts) else 0.0


# ---------------------------------------------------------------- ring re-indexing
# Visvalingam–Whyatt, Reumann–Witkam, Opheim, Lang, Zhao–Saalfeld and the index engines all
# simplify by *removing* vertices, so each output is a subsequence of the input ring with
# endpoints kept.  An engine returns the kept index list for one ring's XY; `_lw_geom` drives
# LineString/Ring/Polygon/Multi* and re-indexes the ORIGINAL coordinates, preserving any Z.

def _xy(coords: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(coords[:, :2], dtype=np.float64)


def _lw_geom(geom, keep):
    gt = geom.geom_type
    if gt in ("LineString", "LinearRing"):
        coords = np.asarray(geom.coords)
        out = coords[np.asarray(keep(coords), dtype=np.int64)]
        ctor = shapely.LinearRing if gt == "LinearRing" else shapely.LineString
        return ctor(out) if len(out) >= (4 if gt == "LinearRing" else 2) else geom
    if gt == "Polygon":
        ec = np.asarray(geom.exterior.coords)
        ei = np.asarray(keep(ec), dtype=np.int64)
        ext = ec[ei] if len(ei) >= 4 else ec
        holes = []
        for r in geom.interiors:
            rc = np.asarray(r.coords)
            ri = np.asarray(keep(rc), dtype=np.int64)
            holes.append(rc[ri] if len(ri) >= 4 else rc)
        return shapely.Polygon(ext, holes)
    if gt.startswith("Multi") or gt == "GeometryCollection":
        return type(geom)([_lw_geom(g, keep) for g in geom.geoms])
    return geom  # Point and friends pass through


def _linewise(geoms: np.ndarray, keep) -> np.ndarray:
    return np.array([_lw_geom(g, keep) for g in geoms], dtype=object)


# ---------------------------------------------------------------- multi-engine registry
# _BACKENDS[method] = {engine_name: (description, fn)}; first inserted engine is the default.
_BACKENDS: dict[str, dict[str, tuple[str, "callable"]]] = {}


def _register(method: str, engine: str, desc: str, fn) -> None:
    _BACKENDS.setdefault(method, {})[engine] = (desc, fn)


# Douglas–Peucker via shapely/GEOS — whole-array, topology-preserving (the default engine).
def _dp_geos(geoms: np.ndarray, params: dict) -> np.ndarray:
    tol = float(params["tolerance"])
    return shapely.simplify(geoms, tol, preserve_topology=params.get("preserve_topology", True))


_register("douglas_peucker", "geos", "shapely/GEOS", _dp_geos)


def _area_of(params: dict) -> float:
    # VW threshold is an effective area; derive it from the length tolerance unless `area` given.
    return float(params.get("area", float(params["tolerance"]) ** 2))


# Visvalingam–Whyatt — `simplification` wheel (rust `geo`, BlueOak-1.0.0).
try:
    from simplification.cutil import simplify_coords_vw_idx as _vw_idx_simpl

    def _vw_simplification(geoms: np.ndarray, params: dict) -> np.ndarray:
        area = _area_of(params)
        return _linewise(geoms, lambda c: _vw_idx_simpl(_xy(c), area))

    _register("visvalingam", "simplification", "simplification/rust-geo (BlueOak-1.0.0)", _vw_simplification)
except ImportError:  # pragma: no cover
    pass

# Reumann–Witkam / Opheim / Lang / Douglas–Peucker (psimpl, C++) + Zhao–Saalfeld (clean-room).
try:
    from . import _simplify as _cpp

    def _dp_psimpl(geoms, params):
        tol = float(params["tolerance"])
        return _linewise(geoms, lambda c: _cpp.douglas_peucker(_xy(c), tol))

    def _reumann_witkam(geoms, params):
        tol = float(params["tolerance"])
        return _linewise(geoms, lambda c: _cpp.reumann_witkam(_xy(c), tol))

    def _opheim(geoms, params):
        dmin = float(params.get("dmin", params["tolerance"]))
        dmax = float(params.get("dmax", dmin * 10.0))
        return _linewise(geoms, lambda c: _cpp.opheim(_xy(c), dmin, dmax))

    def _lang(geoms, params):
        tol = float(params["tolerance"])
        look_ahead = int(params.get("look_ahead", 8))
        return _linewise(geoms, lambda c: _cpp.lang(_xy(c), tol, look_ahead))

    def _zhao_saalfeld(geoms, params):
        tol = float(params["tolerance"])
        return _linewise(geoms, lambda c: _cpp.zhao_saalfeld(_xy(c), tol))

    _register("douglas_peucker", "psimpl", "psimpl (MPL-1.1, C++)", _dp_psimpl)
    _register("reumann_witkam", "psimpl", "psimpl (MPL-1.1, C++)", _reumann_witkam)
    _register("opheim", "psimpl", "psimpl (MPL-1.1, C++)", _opheim)
    _register("lang", "psimpl", "psimpl (MPL-1.1, C++)", _lang)
    _register("zhao_saalfeld", "cpp", "gplod sleeve (clean-room, AutoCarto-13)", _zhao_saalfeld)
except ImportError:  # pragma: no cover
    pass

# Douglas–Peucker + Visvalingam–Whyatt (Rust `geo` crate, pyo3) — the Rust engine / extension
# point for the wider Rust ecosystem.
try:
    from . import _simplify_rs as _rs

    def _dp_rust(geoms, params):
        tol = float(params["tolerance"])
        return _linewise(geoms, lambda c: _rs.rdp_idx(_xy(c).ravel(), tol))

    def _vw_rust(geoms, params):
        area = _area_of(params)
        return _linewise(geoms, lambda c: _rs.vw_idx(_xy(c).ravel(), area))

    _register("douglas_peucker", "rust", "rust geo crate (MIT/Apache-2.0)", _dp_rust)
    _register("visvalingam", "rust", "rust geo crate (MIT/Apache-2.0)", _vw_rust)
except ImportError:  # pragma: no cover
    pass

# Visvalingam–Whyatt alias (shares the same engine table).
if "visvalingam" in _BACKENDS:
    _BACKENDS["visvalingam_whyatt"] = _BACKENDS["visvalingam"]


def available_methods() -> list[str]:
    """Methods with at least one registered engine (§5.3)."""
    return sorted(_BACKENDS)


def backends_for(method: str) -> list[str]:
    """Engine names available for `method`, default first."""
    return list(_BACKENDS.get(method, {}))


def available_backends() -> dict[str, list[str]]:
    """{method: [engine, ...]} for every registered method."""
    return {m: list(e) for m, e in sorted(_BACKENDS.items())}


def generalize(geoms: np.ndarray, method: str, params: dict, *, mode: str,
               engine: str | None = None) -> GeneralizeResult:
    """Apply a generalization method/engine, failing loud on a missing capability (§8.4).

    The engine is chosen by the `engine` kwarg, else `params['engine']`, else the method's
    default (first-registered).  In best_effort an unknown method falls back to douglas_peucker
    and an unknown engine to the method's default; strict mode raises instead.
    """
    req_engine = engine or params.get("engine")
    actual_method = method
    if method not in _BACKENDS:
        if mode == "strict":
            raise MissingBackendError(
                f"no backend for method {method!r}; available: {available_methods()} "
                f"(strict mode fails loud, §8.4). Use mode=best_effort to substitute."
            )
        actual_method, req_engine = "douglas_peucker", None
    engines = _BACKENDS[actual_method]
    eng = req_engine or next(iter(engines))
    if eng not in engines:
        if mode == "strict":
            raise MissingBackendError(
                f"method {actual_method!r} has no engine {eng!r}; available engines: "
                f"{list(engines)} (§8.4). Use mode=best_effort to substitute the default."
            )
        eng = next(iter(engines))
    desc, fn = engines[eng]
    inp = _avg_vertices(geoms)
    out_geoms = fn(geoms, params)
    return GeneralizeResult(
        geoms=out_geoms,
        method=actual_method,
        backend=f"{eng}: {desc}",
        engine=eng,
        tolerance_crs_units=float(params.get("tolerance", 0.0)),
        input_avg_vertices=inp,
        output_avg_vertices=_avg_vertices(out_geoms),
    )
