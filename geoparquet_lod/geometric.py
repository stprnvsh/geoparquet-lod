"""Geometric LOD — simplification backends (§5, §W5).

Backends satisfy the contract: given a geometry array and params, return a same-length,
same-order array of simplifications (§5.3).  ``method`` is informational to readers —
output is plain geometry.  In-process backends ship by default; a missing backend
fails loud in strict mode (§8.4).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely


class MissingBackendError(RuntimeError):
    """A requested method/backend is unavailable (§8.4)."""


@dataclass
class GeneralizeResult:
    geoms: np.ndarray
    method: str
    backend: str
    tolerance_crs_units: float
    input_avg_vertices: float
    output_avg_vertices: float


def _avg_vertices(geoms: np.ndarray) -> float:
    counts = shapely.get_num_coordinates(geoms)
    return float(np.mean(counts)) if len(counts) else 0.0


# --------------------------------------------------------------- Douglas-Peucker (GEOS)
def _douglas_peucker(geoms: np.ndarray, params: dict) -> np.ndarray:
    tol = float(params["tolerance"])
    return shapely.simplify(geoms, tol, preserve_topology=params.get("preserve_topology", True))


# --------------------------------------------------------------- Visvalingam (effective area)
def _vw_line(coords: np.ndarray, area_threshold: float, closed: bool) -> np.ndarray:
    pts = [tuple(c) for c in coords]
    min_keep = 4 if closed else 2
    while len(pts) > min_keep:
        areas = []
        for i in range(1, len(pts) - 1):
            a, b, c = pts[i - 1], pts[i], pts[i + 1]
            area = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2.0
            areas.append((area, i))
        if not areas:
            break
        area, idx = min(areas)
        if area >= area_threshold:
            break
        del pts[idx]
    return np.asarray(pts, dtype=float)


def _vw_geom(geom, area_threshold: float):
    gt = geom.geom_type
    if gt == "LineString":
        return shapely.LineString(_vw_line(np.asarray(geom.coords), area_threshold, closed=False))
    if gt == "LinearRing":
        return shapely.LinearRing(_vw_line(np.asarray(geom.coords), area_threshold, closed=True))
    if gt == "Polygon":
        ext = _vw_line(np.asarray(geom.exterior.coords), area_threshold, closed=True)
        holes = [_vw_line(np.asarray(r.coords), area_threshold, closed=True) for r in geom.interiors]
        return shapely.Polygon(ext, holes)
    if gt.startswith("Multi") or gt == "GeometryCollection":
        return type(geom)([_vw_geom(g, area_threshold) for g in geom.geoms])
    return geom  # Point and friends pass through


def _visvalingam(geoms: np.ndarray, params: dict) -> np.ndarray:
    tol = float(params["tolerance"])
    # Effective-area threshold in CRS units squared, derived from the length tolerance.
    area_threshold = tol * tol
    return np.array([_vw_geom(g, area_threshold) for g in geoms], dtype=object)


# --------------------------------------------------------------- registry
_BACKENDS = {
    "douglas_peucker": ("shapely/GEOS", _douglas_peucker),
    "visvalingam": ("shapely (effective-area)", _visvalingam),
}


def generalize(geoms: np.ndarray, method: str, params: dict, *, mode: str) -> GeneralizeResult:
    """Apply a generalization method, failing loud on a missing backend (§8.4)."""
    actual_method = method
    if method not in _BACKENDS:
        if mode == "strict":
            raise MissingBackendError(
                f"no backend for method {method!r}; available: {sorted(_BACKENDS)} "
                f"(strict mode fails loud, §8.4). Use mode=best_effort to substitute."
            )
        actual_method = "douglas_peucker"  # nearest in-process substitute
    backend_name, fn = _BACKENDS[actual_method]
    inp = _avg_vertices(geoms)
    out_geoms = fn(geoms, params)
    return GeneralizeResult(
        geoms=out_geoms,
        method=actual_method,
        backend=backend_name,
        tolerance_crs_units=float(params.get("tolerance", 0.0)),
        input_avg_vertices=inp,
        output_avg_vertices=_avg_vertices(out_geoms),
    )
