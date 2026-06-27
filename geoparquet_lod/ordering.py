"""Spatial ordering (format §4.2, writer §W4.2).

Default Hilbert ordering by a representative ``sort_point`` so that row-group bbox
statistics are tight and pruning is effective.  Ordering is transparent to
correctness — it only affects pruning quality.
"""
from __future__ import annotations

import numpy as np
import shapely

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
        # First coordinate of each geometry.
        pts = shapely.get_point(shapely.force_2d(geoms), 0)
        # get_point only works on lines; fall back to representative point otherwise.
        bad = shapely.is_missing(pts)
        if bad.any():
            rep = shapely.point_on_surface(geoms[bad])
            pts = pts.copy()
            pts[bad] = rep
        return shapely.get_x(pts), shapely.get_y(pts)
    raise ValueError(f"unknown sort_point: {sort_point!r}")


def _to_grid(vals: np.ndarray, bits: int) -> np.ndarray:
    lo = float(np.nanmin(vals))
    hi = float(np.nanmax(vals))
    n = (1 << bits) - 1
    if hi <= lo:
        return np.zeros(len(vals), dtype=np.int64)
    g = np.floor((vals - lo) / (hi - lo) * n)
    return np.clip(g, 0, n).astype(np.int64)


def hilbert_d(x: np.ndarray, y: np.ndarray, bits: int = _HILBERT_BITS) -> np.ndarray:
    """Vectorised Hilbert distance for integer grid coordinates in ``[0, 2**bits)``.

    Standard rotation-based ``xy2d`` (Wikipedia), vectorised over numpy arrays.
    """
    x = x.astype(np.int64).copy()
    y = y.astype(np.int64).copy()
    d = np.zeros(len(x), dtype=np.int64)
    s = 1 << (bits - 1)
    while s > 0:
        rx = ((x & s) > 0).astype(np.int64)
        ry = ((y & s) > 0).astype(np.int64)
        d += (s * s) * ((3 * rx) ^ ry)
        # rotate quadrant where ry == 0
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
    """Z-order (Morton) interleave, for ``curve: z``."""
    d = np.zeros(len(x), dtype=np.int64)
    for b in range(bits):
        d |= ((x >> b) & 1) << (2 * b)
        d |= ((y >> b) & 1) << (2 * b + 1)
    return d


def ordering_key(geoms: np.ndarray, curve: str, sort_point: str) -> np.ndarray:
    """Return a per-row integer ordering key for the configured curve (§4.2)."""
    if curve == "none":
        return np.arange(len(geoms), dtype=np.int64)
    xs, ys = _representative_points(geoms, sort_point)
    gx = _to_grid(xs, _HILBERT_BITS)
    gy = _to_grid(ys, _HILBERT_BITS)
    if curve == "hilbert":
        return hilbert_d(gx, gy)
    if curve == "z":
        return _morton_d(gx, gy)
    raise NotImplementedError(f"ordering curve {curve!r} not implemented (try hilbert|z|none)")


def order_indices(geoms: np.ndarray, curve: str, sort_point: str) -> np.ndarray:
    """Stable argsort of rows by the ordering key (§4.2)."""
    keys = ordering_key(geoms, curve, sort_point)
    return np.argsort(keys, kind="stable")
