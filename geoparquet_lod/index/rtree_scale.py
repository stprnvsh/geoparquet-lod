"""``rtree_scale`` — the scale-fused 3D-box R-tree (format §7.4.1).

Static, packed, bottom-up R-tree over (minx, miny, maxx, maxy, min_scale, max_scale)
boxes in Hilbert leaf order.  A node is descended iff its spatial box overlaps the
query rectangle AND its half-open scale span contains S (``min_scale <= S < max_scale``),
fusing spatial and semantic pruning in one descent.

Tree navigation is positional (no child pointers, §7.4.1): the children of internal
node ``i`` on level ``L`` are the contiguous run of up to ``node_size`` nodes on level
``L-1`` starting at ``i * node_size``.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

# Field order within a node record is NORMATIVE (§7.4.1).
_FIELDS = ("minx", "miny", "maxx", "maxy", "min_scale", "max_scale")
_COORD_DTYPE = {0: "<f8", 1: "<f4"}   # coord_type
_SCALE_DTYPE = {0: "<f8", 1: "<f4"}   # scale_type
_COORD_CODE = {"float64": 0, "float32": 1}


def build_levels(bounds: np.ndarray, scales: np.ndarray, node_size: int) -> list[np.ndarray]:
    """Bottom-up packed levels.  Level 0 = leaves in row order; last level = root."""
    leaves = np.empty((len(bounds), 6), dtype=np.float64)
    leaves[:, 0:4] = bounds
    leaves[:, 4:6] = scales
    levels = [leaves]
    while len(levels[-1]) > 1:
        child = levels[-1]
        n_parents = (len(child) + node_size - 1) // node_size
        parents = np.empty((n_parents, 6), dtype=np.float64)
        for p in range(n_parents):
            grp = child[p * node_size : (p + 1) * node_size]
            parents[p, 0] = grp[:, 0].min()   # minx
            parents[p, 1] = grp[:, 1].min()   # miny
            parents[p, 2] = grp[:, 2].max()   # maxx
            parents[p, 3] = grp[:, 3].max()   # maxy
            parents[p, 4] = grp[:, 4].min()   # min_scale (union low)
            parents[p, 5] = grp[:, 5].max()   # max_scale (union high)
        levels.append(parents)
    return levels


def serialize(levels: list[np.ndarray], node_size: int,
              coord_type: str = "float64", scale_type: str = "float64") -> bytes:
    """Serialize per the §7.4.1 byte layout (all scalar fields little-endian)."""
    cc, sc = _COORD_CODE[coord_type], _COORD_CODE[scale_type]
    rec_dtype = np.dtype([("spatial", _COORD_DTYPE[cc], (4,)), ("scale", _SCALE_DTYPE[sc], (2,))])
    num_items = len(levels[0])
    num_levels = len(levels)
    out = bytearray()
    out += struct.pack("<QIIII", num_items, node_size, num_levels, cc, sc)
    for level in levels:  # bottom-up, level 0 first
        out += struct.pack("<Q", len(level))
        rec = np.empty(len(level), dtype=rec_dtype)
        rec["spatial"] = level[:, 0:4]
        rec["scale"] = level[:, 4:6]
        out += rec.tobytes()
    return bytes(out)


@dataclass
class ParsedTree:
    num_items: int
    node_size: int
    num_levels: int
    coord_type: int
    scale_type: int
    levels: list[np.ndarray]  # each (count, 6) float64, bottom-up


def parse(payload: bytes) -> ParsedTree:
    """Parse a serialized rtree_scale payload back into levels."""
    num_items, node_size, num_levels, cc, sc = struct.unpack("<QIIII", payload[:24])
    rec_dtype = np.dtype([("spatial", _COORD_DTYPE[cc], (4,)), ("scale", _SCALE_DTYPE[sc], (2,))])
    rec_size = rec_dtype.itemsize
    pos = 24
    levels = []
    for _ in range(num_levels):
        (count,) = struct.unpack("<Q", payload[pos : pos + 8])
        pos += 8
        rec = np.frombuffer(payload, dtype=rec_dtype, count=count, offset=pos)
        pos += count * rec_size
        arr = np.empty((count, 6), dtype=np.float64)
        arr[:, 0:4] = rec["spatial"]
        arr[:, 4:6] = rec["scale"]
        levels.append(arr)
    return ParsedTree(num_items, node_size, num_levels, cc, sc, levels)


def _node_matches(node: np.ndarray, qbox: tuple, s: float) -> bool:
    qminx, qminy, qmaxx, qmaxy = qbox
    minx, miny, maxx, maxy, min_scale, max_scale = node
    spatial = not (maxx < qminx or minx > qmaxx or maxy < qminy or miny > qmaxy)
    scale = min_scale <= s < max_scale  # half-open (§4.7)
    return spatial and scale


def query(tree: ParsedTree, qbox: tuple, s: float) -> list[int]:
    """Descend the tree; return sorted row positions overlapping qbox and visible at S."""
    if tree.num_items == 0:
        return []
    results: list[int] = []
    node_size = tree.node_size
    top = tree.num_levels - 1

    def descend(level: int, idx: int) -> None:
        node = tree.levels[level][idx]
        if not _node_matches(node, qbox, s):
            return
        if level == 0:
            results.append(idx)
            return
        child_level = level - 1
        n_child = len(tree.levels[child_level])
        start = idx * node_size
        end = min(start + node_size, n_child)
        for c in range(start, end):
            descend(child_level, c)

    descend(top, 0)
    results.sort()
    return results


def brute_force(bounds: np.ndarray, scales: np.ndarray, qbox: tuple, s: float) -> list[int]:
    """Reference answer: rows overlapping qbox and visible at S (for parity tests)."""
    qminx, qminy, qmaxx, qmaxy = qbox
    overlap = ~((bounds[:, 2] < qminx) | (bounds[:, 0] > qmaxx)
                | (bounds[:, 3] < qminy) | (bounds[:, 1] > qmaxy))
    visible = (scales[:, 0] <= s) & (s < scales[:, 1])
    return list(np.where(overlap & visible)[0])


def build_payload(bounds: np.ndarray, scales: np.ndarray, *, node_size: int = 16,
                  coord_type: str = "float64", scale_type: str = "float64") -> tuple[bytes, dict]:
    """Build + serialize an rtree_scale; return (payload, descriptor_params)."""
    levels = build_levels(bounds, scales, node_size)
    payload = serialize(levels, node_size, coord_type, scale_type)
    params = {
        "node_size": node_size,
        "coord_type": coord_type,
        "scale_type": scale_type,
        "scale_convention": "denominator",
    }
    return payload, params


# --------------------------------------------------------------------------- #
# Out-of-core construction (continent scale).                                  #
#                                                                              #
# The in-RAM path (build_levels + serialize) allocates the whole leaf array    #
# AND the whole serialized byte string at once — ~35 GB at 250M rows, and it   #
# aggregates parents in a Python loop (O(n/node_size) iterations).  The two    #
# functions below build the SAME bytes from an on-disk leaf memmap: the big    #
# level-0 array never enters RAM (it is streamed in chunks), parent levels are #
# reduced with vectorised reshape+min/max, and the payload is written directly #
# to the output file.  Verified byte-identical to serialize(build_levels(...)).#
# --------------------------------------------------------------------------- #

# Indices into a (·,6) box row, split by reduction direction.
_MIN_FIELDS = (0, 1, 4)  # minx, miny, min_scale  -> reduce with min
_MAX_FIELDS = (2, 3, 5)  # maxx, maxy, max_scale  -> reduce with max


def _reduce_parents(child, child_len, node_size, chunk_parents=1_000_000):
    """One bottom-up level: group `child` (memmap or ndarray) into parents of
    `node_size`, reducing min/max fields.  Processed in chunks so a memmap child
    is never fully materialised."""
    n_parents = (child_len + node_size - 1) // node_size
    parents = np.empty((n_parents, 6), dtype=np.float64)
    for p0 in range(0, n_parents, chunk_parents):
        p1 = min(p0 + chunk_parents, n_parents)
        lo, hi = p0 * node_size, min(p1 * node_size, child_len)
        block = np.asarray(child[lo:hi])              # materialise just this chunk
        full = (p1 - p0) * node_size
        if block.shape[0] < full:                     # pad the last ragged group
            pad = np.empty((full - block.shape[0], 6), np.float64)
            pad[:, _MIN_FIELDS] = np.inf
            pad[:, _MAX_FIELDS] = -np.inf
            block = np.vstack([block, pad])
        block = block.reshape(p1 - p0, node_size, 6)
        for f in _MIN_FIELDS:
            parents[p0:p1, f] = block[:, :, f].min(axis=1)
        for f in _MAX_FIELDS:
            parents[p0:p1, f] = block[:, :, f].max(axis=1)
    return parents


def build_levels_above(leaves: np.ndarray, n: int, node_size: int) -> list[np.ndarray]:
    """Bottom-up parent levels (level 1 .. root) from an on-disk leaf memmap.

    Level 0 (the leaves) stays on disk and is NOT returned.  Level 1 has
    ceil(n/node_size) rows (small) and every higher level is smaller still, so
    the returned list is comfortably in RAM even for a whole continent."""
    above: list[np.ndarray] = []
    child, child_len = leaves, n
    while child_len > 1:
        parents = _reduce_parents(child, child_len, node_size)
        above.append(parents)
        child, child_len = parents, len(parents)
    return above


def serialize_streaming(out, leaves: np.ndarray, n: int, levels_above: list[np.ndarray],
                        node_size: int, coord_type: str = "float64",
                        scale_type: str = "float64") -> int:
    """Write the GPLD-framed rtree_scale blob straight to file object `out`.

    Byte-for-byte identical to ``framing.make_blob("rtree_scale",
    serialize(build_levels(...)))`` but the level-0 records are streamed from the
    `leaves` memmap in chunks instead of materialising the whole payload.
    Returns the number of bytes written (the full framed blob length)."""
    from . import framing

    cc, sc = _COORD_CODE[coord_type], _COORD_CODE[scale_type]
    rec_dtype = np.dtype([("spatial", _COORD_DTYPE[cc], (4,)), ("scale", _SCALE_DTYPE[sc], (2,))])
    rec_size = rec_dtype.itemsize
    num_levels = 1 + len(levels_above)
    payload_len = 24 + (8 + n * rec_size) + sum(8 + len(lv) * rec_size for lv in levels_above)

    # GPLD framing header (§7.3) + rtree header (§7.4.1).
    out.write(framing.MAGIC + struct.pack("<HHQ", framing.HEADER_VERSION,
                                          framing.KIND_CODES["rtree_scale"], payload_len))
    out.write(struct.pack("<QIIII", n, node_size, num_levels, cc, sc))

    def _emit(level, count):
        out.write(struct.pack("<Q", count))
        CH = 2_000_000
        for i0 in range(0, count, CH):
            i1 = min(i0 + CH, count)
            block = np.asarray(level[i0:i1])
            rec = np.empty(i1 - i0, dtype=rec_dtype)
            rec["spatial"] = block[:, 0:4]
            rec["scale"] = block[:, 4:6]
            out.write(rec.tobytes())

    _emit(leaves, n)                       # level 0 — streamed from the memmap
    for lv in levels_above:                # levels 1..root — already in RAM
        _emit(lv, len(lv))
    return framing.HEADER_SIZE + payload_len
