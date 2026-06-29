"""GPU-ready quantized geometry — M5: `gpu_geometry` footer-external blob (kind_code 16, §7.4).

A struct-of-arrays geometry (M2) is full f64; for wire size + SIMD-friendly decode this packs the
same coordinates as **quantized int32** on a per-blob affine grid, with a lightweight
frame-of-reference delta codec (delta → zigzag → minimum fixed byte width — a StreamVByte/PFor-
class encoding that decodes with a vectorised cumsum; no SIMD claim, the win is wire size).

It is a self-identifying `GPLD` blob placed before the footer (like `rtree_scale`), so an unaware
GeoParquet reader never touches it and falls back to the WKB primary.  **Agreement invariant**
(verified in tests / the validator): dequantising row *i* reproduces the original geometry within
the grid `scale` (≤ half a cell per axis).
"""
from __future__ import annotations

import struct

import numpy as np
import shapely

from .index import framing

_HEAD = "<4dQ II"  # origin_x, origin_y, scale_x, scale_y, n_coords, n_offset_levels, geometry_type


def _grid(lo: float, hi: float, bits: int) -> float:
    span = max(hi - lo, 1e-12)
    return span / float((1 << bits) - 1)


def _pack_for(vals_u32: np.ndarray) -> bytes:
    """Frame-of-reference: store a u32 stream at the minimum fixed byte width (1/2/4)."""
    if len(vals_u32) == 0:
        return bytes([1])
    mx = int(vals_u32.max())
    width = 1 if mx < 256 else 2 if mx < 65536 else 4
    dt = {1: np.uint8, 2: np.uint16, 4: np.uint32}[width]
    return bytes([width]) + vals_u32.astype(dt).tobytes()


def _unpack_for(buf: bytes, off: int, n: int) -> tuple[np.ndarray, int]:
    width = buf[off]; off += 1
    dt = {1: np.uint8, 2: np.uint16, 4: np.uint32}[width]
    arr = np.frombuffer(buf, dt, n, off).astype(np.uint32)
    return arr, off + n * width


def _delta_zigzag(q: np.ndarray) -> np.ndarray:
    d = np.empty(len(q), dtype=np.int64)
    if len(q):
        d[0] = q[0]
        d[1:] = np.diff(q.astype(np.int64))
    return ((d << 1) ^ (d >> 63)).astype(np.uint64).astype(np.uint32)  # zigzag


def _un_delta_zigzag(z: np.ndarray) -> np.ndarray:
    zi = z.astype(np.int64)
    d = (zi >> 1) ^ -(zi & 1)
    return np.cumsum(d)


def build(geoms: np.ndarray, *, bits: int = 24) -> tuple[bytes, dict]:
    """Build the framed `gpu_geometry` blob for a geometry array.  Returns (blob, descriptor)."""
    gt, coords, offsets = shapely.to_ragged_array(geoms)
    if len(coords) == 0:
        coords = np.zeros((0, 2))
    ox, oy = float(coords[:, 0].min(initial=0.0)), float(coords[:, 1].min(initial=0.0))
    hx, hy = float(coords[:, 0].max(initial=0.0)), float(coords[:, 1].max(initial=0.0))
    sx, sy = _grid(ox, hx, bits), _grid(oy, hy, bits)
    qx = np.round((coords[:, 0] - ox) / sx).astype(np.int64)
    qy = np.round((coords[:, 1] - oy) / sy).astype(np.int64)

    payload = bytearray()
    payload += struct.pack(_HEAD, ox, oy, sx, sy, len(coords), len(offsets), int(gt))
    for off in offsets:
        a = np.asarray(off, dtype=np.uint32)
        payload += struct.pack("<Q", len(a)) + a.tobytes()
    payload += _pack_for(_delta_zigzag(qx))
    payload += _pack_for(_delta_zigzag(qy))
    desc = {"kind": "gpu_geometry", "encoding": "quantized_soa_for_delta", "bits": bits,
            "geometry_type": int(gt), "grid": {"origin": [ox, oy], "scale": [sx, sy]},
            "vertex_count": int(len(coords))}
    return framing.make_blob("gpu_geometry", bytes(payload)), desc


def decode(payload: bytes) -> np.ndarray:
    """Dequantise a `gpu_geometry` payload (unframed) back to shapely geometries."""
    ox, oy, sx, sy, n, nlev, gt = struct.unpack_from(_HEAD, payload, 0)
    off = struct.calcsize(_HEAD)
    offsets = []
    for _ in range(nlev):
        (m,) = struct.unpack_from("<Q", payload, off); off += 8
        offsets.append(np.frombuffer(payload, np.uint32, m, off).astype(np.int64)); off += m * 4
    zx, off = _unpack_for(payload, off, n)
    zy, off = _unpack_for(payload, off, n)
    x = ox + _un_delta_zigzag(zx) * sx
    y = oy + _un_delta_zigzag(zy) * sy
    coords = np.column_stack([x, y])
    return shapely.from_ragged_array(shapely.GeometryType(gt), coords, tuple(offsets) or None)
