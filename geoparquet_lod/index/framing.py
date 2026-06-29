"""Index blob framing — self-identifying header + offset-from-footer placement (§7.2, §7.3).

A blob is ``GPLD`` magic + header_version (u16) + kind_code (u16) + payload_length (u64)
+ payload, placed in the file bytes *before* the Parquet footer so unaware readers never
touch it.  ``footer_offset`` is measured backward from the start of the footer to the
start of the blob (chosen for rewrite survival, §7.2).
"""
from __future__ import annotations

import struct

MAGIC = b"GPLD"
HEADER_VERSION = 1
HEADER_SIZE = 16  # magic(4) + version(2) + kind_code(2) + payload_length(8)

KIND_CODES = {
    "none": 0,
    "hilbert_rtree": 1,
    "rtree_scale": 2,
    "kdtree": 3,
    "grid": 4,
    "quadtree": 5,
    "hilbert_range": 6,
    # 7-15 reserved for future spatial indexes; 16+ for encoding / render / tile blobs (§7.4).
    "gpu_geometry": 16,    # M5: quantized int32 SoA geometry
    "tess_mesh": 17,       # M7: pre-tessellated polygon meshes
    "tile_pyramid": 18,    # M4: {z}/{x}/{y} -> byte-range directory into this file
    "tile_payloads": 19,   # pre-encoded MVT/MLT tiles (opt-in)
    "maplibre_style": 20,  # embedded MapLibre style JSON (opt-in)
}
KIND_NAMES = {v: k for k, v in KIND_CODES.items()}


def make_blob(kind: str, payload: bytes) -> bytes:
    """Frame a payload with the 16-byte GPLD header (§7.3)."""
    kind_code = KIND_CODES[kind]
    header = MAGIC + struct.pack("<HHQ", HEADER_VERSION, kind_code, len(payload))
    return header + payload


def parse_blob(blob: bytes) -> tuple[str, bytes]:
    """Validate the GPLD header and return (kind_name, payload) (§7.3)."""
    if blob[:4] != MAGIC:
        raise ValueError(f"not a GPLD blob (magic={blob[:4]!r})")
    version, kind_code, payload_len = struct.unpack("<HHQ", blob[4:16])
    if version != HEADER_VERSION:
        raise ValueError(f"unsupported GPLD header_version {version}")
    payload = blob[16 : 16 + payload_len]
    if len(payload) != payload_len:
        raise ValueError("truncated GPLD payload")
    return KIND_NAMES.get(kind_code, f"unknown:{kind_code}"), payload


def _footer_start(file_bytes: bytes) -> int:
    if file_bytes[-4:] != b"PAR1":
        raise ValueError("not a Parquet file (missing trailing PAR1)")
    (footer_len,) = struct.unpack("<i", file_bytes[-8:-4])
    return len(file_bytes) - 8 - footer_len


def embed_blobs(parquet_bytes: bytes, blobs: list[bytes]) -> tuple[bytes, list[dict]]:
    """Insert blobs immediately before the footer; return (new_bytes, descriptors).

    Column-chunk offsets in the footer reference earlier bytes and are unaffected; the
    footer is relocated and found by readers via the trailing footer-length field (§7.2).
    """
    if not blobs:
        return parquet_bytes, []
    fs = _footer_start(parquet_bytes)
    body, footer = parquet_bytes[:fs], parquet_bytes[fs:]
    blob_region = b"".join(blobs)
    new_bytes = body + blob_region + footer

    descriptors = []
    total = len(blob_region)
    consumed = 0
    for blob in blobs:
        length = len(blob)
        # footer_offset = bytes from (new) footer start backward to this blob's start.
        footer_offset = total - consumed
        kind_name, _ = parse_blob(blob)
        descriptors.append({"kind": kind_name, "footer_offset": footer_offset, "length": length})
        consumed += length
    return new_bytes, descriptors


def extract_blob(file_bytes: bytes, footer_offset: int, length: int) -> bytes:
    """Locate a blob via the §7.2 reader formula."""
    fs = _footer_start(file_bytes)
    blob_start = fs - footer_offset
    return file_bytes[blob_start : blob_start + length]
