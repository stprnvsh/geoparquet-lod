"""Emit the ``geo`` (GeoParquet 1.1) and ``geo_lod`` (§4) metadata keys."""
from __future__ import annotations

import json

import pyarrow as pa
import pyarrow.parquet as pq
from pyproj import CRS

from .bbox import covering_metadata

SPEC_VERSION = "0.1.1"


def crs_to_projjson(crs: str | None) -> dict | None:
    if crs is None:
        return None
    return json.loads(CRS.from_user_input(crs).to_json())


def build_geo(primary: str, canonical_crs: str, bbox_column: str,
              extra_geometry_columns: list[str] | None = None) -> dict:
    """GeoParquet ``geo`` metadata.  Only the primary column is registered; generalized
    columns are plain WKB binary an unaware reader ignores (§3)."""
    return {
        "version": "1.1.0",
        "primary_column": primary,
        "columns": {
            primary: {
                "encoding": "WKB",
                "geometry_types": [],
                "crs": crs_to_projjson(canonical_crs),
                "covering": covering_metadata(bbox_column),
            }
        },
    }


def build_geo_lod(*, primary: str, canonical_crs: str, ordering: dict,
                  geometric_levels: list[dict], selection_levels: list[dict],
                  indexes: list[dict], processing: dict, dggs: list[dict] | None = None) -> dict:
    out = {
        "version": SPEC_VERSION,
        "primary_column": primary,
        "canonical_crs": _crs_authority(canonical_crs),
        "ordering": ordering,
        "geometric_levels": geometric_levels,
        "selection_levels": selection_levels,
        "indexes": indexes,
        "processing": processing,
    }
    if dggs:                       # optional DGGS cell-id columns (§7.4); omitted when empty
        out["dggs"] = dggs
    return out


def _crs_authority(crs: str) -> dict:
    c = CRS.from_user_input(crs)
    auth = c.to_authority()
    if auth:
        return {"authority": auth[0], "code": int(auth[1]) if auth[1].isdigit() else auth[1]}
    return {"authority": None, "code": None, "wkt": c.to_wkt()}


def attach_metadata(table: pa.Table, geo: dict, geo_lod: dict) -> pa.Table:
    meta = dict(table.schema.metadata or {})
    meta[b"geo"] = json.dumps(geo).encode("utf-8")
    meta[b"geo_lod"] = json.dumps(geo_lod).encode("utf-8")
    return table.replace_schema_metadata(meta)


def read_geo_lod(path_or_bytes) -> dict | None:
    if isinstance(path_or_bytes, (bytes, bytearray)):
        source = pa.BufferReader(pa.py_buffer(path_or_bytes))
    else:
        source = path_or_bytes
    meta = pq.read_schema(source).metadata or {}
    raw = meta.get(b"geo_lod")
    return json.loads(raw) if raw else None
