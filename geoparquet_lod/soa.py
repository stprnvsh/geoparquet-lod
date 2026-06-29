"""GPU-ready geometry — M2: struct-of-arrays (GeoArrow separated) geometry columns.

The WASM reader currently transcodes WKB→Float64Array per feature on every view. A struct-of-
arrays column is already contiguous `x[]`, `y[]` with ring/part **offset** buffers — and those
offsets ARE deck.gl `startIndices` — so the reader can slice coordinate buffers straight into
typed arrays with no per-feature parse.

We build it from `shapely.to_ragged_array` (separated coords + nested offsets) into a plain Arrow
`List<…<Struct<x,y[,z]>>>` column. It is an **optional extra column** referenced only from
`geo_lod` (never the `geo` key), so an unaware GeoParquet reader ignores it and still reads the
WKB primary. Column naming convention: `<geom_column>__soa`.
"""
from __future__ import annotations

import json
import os
import struct

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import shapely

SOA_SUFFIX = "__soa"


def geoms_to_soa(geoms: np.ndarray, *, include_z: bool = False) -> tuple[pa.Array, dict]:
    """Encode a homogeneous geometry array as a GeoArrow-separated (SoA) Arrow array.

    Returns (arrow_array, descriptor).  Coordinates are a separated `Struct<x,y[,z]>`; ring/part/
    geometry nesting is applied via int32 `List` offsets (innermost→outermost), exactly the
    `shapely.to_ragged_array` layout — so `descriptor.offset_levels` offsets double as deck.gl
    `startIndices` at each level.
    """
    gt, coords, offsets = shapely.to_ragged_array(geoms, include_z=include_z)
    fields = [pa.array(np.ascontiguousarray(coords[:, 0])), pa.array(np.ascontiguousarray(coords[:, 1]))]
    names = ["x", "y"]
    if coords.shape[1] > 2:
        fields.append(pa.array(np.ascontiguousarray(coords[:, 2])))
        names.append("z")
    arr: pa.Array = pa.StructArray.from_arrays(fields, names)
    for off in offsets:  # innermost first (rings) → outermost (geometries)
        arr = pa.ListArray.from_arrays(pa.array(np.asarray(off, dtype=np.int64), pa.int32()), arr)
    desc = {
        "encoding": "geoarrow_separated_soa",
        "geometry_type": int(gt),
        "dims": int(coords.shape[1]),
        "offset_levels": len(offsets),
        "vertex_count": int(coords.shape[0]),
    }
    return arr, desc


def soa_to_geoms(arr: pa.Array, geometry_type: int, dims: int) -> np.ndarray:
    """Inverse of `geoms_to_soa` — reconstruct shapely geometries (round-trip / validation)."""
    offsets: list[np.ndarray] = []
    node = arr
    while pa.types.is_list(node.type):
        offsets.insert(0, np.asarray(node.offsets))  # outermost peeled first → prepend
        node = node.values
    xs = np.asarray(node.field("x")); ys = np.asarray(node.field("y"))
    cols = [xs, ys] + ([np.asarray(node.field("z"))] if dims > 2 else [])
    coords = np.column_stack(cols)
    return shapely.from_ragged_array(shapely.GeometryType(geometry_type), coords, tuple(offsets) or None)


# ---------------------------------------------------------------- out-of-core column addition
def _footer_start(fh) -> int:
    fh.seek(0, 2)
    size = fh.tell()
    fh.seek(size - 8)
    footer_len = struct.unpack("<i", fh.read(4))[0]
    if fh.read(4) != b"PAR1":
        raise ValueError("not a parquet file (missing trailing PAR1)")
    return size - 8 - footer_len


def _index_blob_specs(path: str, geo_lod: dict) -> list[tuple[int, int]]:
    """(start, length) of each footer-external GPLD index blob in `path` — seek only, no read."""
    specs = []
    with open(path, "rb") as fh:
        fs = _footer_start(fh)
        for d in geo_lod.get("indexes", []):
            if "footer_offset" in d and "length" in d:
                specs.append((fs - int(d["footer_offset"]), int(d["length"])))
    return specs


def _splice_blobs(src_path: str, dest_path: str, specs: list[tuple[int, int]], chunk: int = 64 << 20) -> None:
    """Copy `src`'s index blobs in front of `dest`'s footer, streaming in chunks (bounded RAM)."""
    if not specs:
        return
    with open(dest_path, "r+b") as d:
        fs = _footer_start(d)
        d.seek(fs)
        footer = d.read()           # footer + len + magic — small
        d.seek(fs)
        d.truncate()
        with open(src_path, "rb") as s:
            for start, length in specs:
                s.seek(start)
                rem = length
                while rem:
                    b = s.read(min(chunk, rem))
                    if not b:
                        break
                    d.write(b)
                    rem -= len(b)
        d.write(footer)


def add_soa_columns(path: str, out: str | None = None, *, batch_rows: int = 20000,
                    progress=None) -> str:
    """Add `<col>__soa` GeoArrow columns to an existing GP-LOD file — OUT-OF-CORE.

    Streams row groups (never the whole table in RAM): per batch, decode each geometry column
    (primary + geometric levels) to a struct-of-arrays column, write incrementally; then copy the
    existing footer-external index blobs straight from source→output (row order preserved, so the
    rtree leaf order and `footer_offset`/`length` stay valid).  Bounded memory for any file size.
    """
    out_final = out or path
    tmp = out_final + ".soa.tmp"
    pf = pq.ParquetFile(path)
    meta = pf.schema_arrow.metadata or {}
    geo_lod = json.loads(meta[b"geo_lod"])
    geo = meta.get(b"geo")
    n = pf.metadata.num_rows
    targets = [geo_lod["primary_column"]] + [g["column"] for g in geo_lod.get("geometric_levels", [])]
    specs = _index_blob_specs(path, geo_lod)

    writer = None
    schema = None
    done = 0
    for rb in pf.iter_batches(batch_size=batch_rows):
        cols = {f.name: rb.column(f.name) for f in rb.schema}
        descs = {}
        for name in targets:
            geoms = shapely.from_wkb(rb.column(name).to_numpy(zero_copy_only=False))
            arr, desc = geoms_to_soa(geoms)
            cols[name + SOA_SUFFIX] = arr
            descs[name] = desc
        nb = pa.record_batch(cols)
        if writer is None:
            geo_lod.setdefault("gpu", {})["soa"] = [
                {"column": name + SOA_SUFFIX, "source_column": name, "encoding": "geoarrow_separated_soa",
                 "geometry_type": descs[name]["geometry_type"], "dims": descs[name]["dims"],
                 "offset_levels": descs[name]["offset_levels"]}
                for name in targets]
            md = {b"geo_lod": json.dumps(geo_lod).encode()}
            if geo:
                md[b"geo"] = geo
            schema = nb.schema.with_metadata(md)
            writer = pq.ParquetWriter(tmp, schema, compression="snappy")
        writer.write(pa.Table.from_batches([nb], schema=schema), row_group_size=batch_rows)
        done += rb.num_rows
        if progress and done % 200000 < batch_rows:
            progress(done, n)
    if writer is not None:
        writer.close()
    _splice_blobs(path, tmp, specs)
    os.replace(tmp, out_final)
    return out_final


# ---------------------------------------------------------------- coarse "overview" LOD level
WMTS_SCALE_Z0 = 559082264.0287178  # GoogleMapsCompatible denominator at z0


def add_overview_level(path: str, out: str | None = None, *, new_column: str = "geometry_z4",
                       source_column: str = "geometry_z6", class_column: str = "road_class",
                       keep_classes=("motorway", "trunk"), tolerance: float = 0.01,
                       min_zoom: float = 5.0, batch_rows: int = 20000, progress=None) -> dict:
    """Add a coarse *overview* geometric LOD that physically stores geometry for ONLY the most
    important classes (e.g. motorway/trunk) over the most-zoomed-out band — empty geometry for
    every other row — so a continental view fetches + decodes ~10x less.  OUT-OF-CORE.

    The format already drops minor classes at small scale *semantically* (vis_max_scale), but the
    geometry column it reads there is still the full LOD, so the reader fetches and decodes every
    row's geometry just to throw most away.  This bakes the selection into the bytes: a new
    `<new_column>` (+ its `__soa`) carries simplified geometry for `keep_classes` and an empty
    LineString elsewhere — empty rows cost ~0 bytes (snappy) and decode to 0 vertices.

    `new_column` becomes the first geometric level over `[scale_at(min_zoom), 1e12]`, and the
    previously top-most level's `max_scale` is capped to that boundary so the bands stay a clean
    half-open partition.  Streams row groups in order (rtree leaf order preserved) and re-splices
    the index, exactly like :func:`add_soa_columns`.
    """
    out_final = out or path
    tmp = out_final + ".ov.tmp"
    min_scale = WMTS_SCALE_Z0 / 2.0 ** min_zoom
    pf = pq.ParquetFile(path)
    meta = pf.schema_arrow.metadata or {}
    geo_lod = json.loads(meta[b"geo_lod"])
    geo = meta.get(b"geo")
    n = pf.metadata.num_rows
    keep = set(keep_classes)
    soa_col = new_column + SOA_SUFFIX
    src_type = pf.schema_arrow.field(source_column).type  # match WKB binary/large_binary exactly
    specs = _index_blob_specs(path, geo_lod)
    empty_geom = shapely.from_wkt("LINESTRING EMPTY")  # 0-vertex line: ~0 bytes, decodes to nothing

    writer = None
    schema = None
    done = kept = verts = 0
    for rb in pf.iter_batches(batch_size=batch_rows):
        cols = {f.name: rb.column(f.name) for f in rb.schema}
        cls = rb.column(class_column).to_numpy(zero_copy_only=False)
        major = np.fromiter((c in keep for c in cls), dtype=bool, count=len(cls))
        src = shapely.from_wkb(rb.column(source_column).to_numpy(zero_copy_only=False))
        ov_geoms = np.full(len(cls), empty_geom, dtype=object)
        if major.any():
            ov_geoms[major] = shapely.simplify(src[major], tolerance, preserve_topology=False)
        arr, desc = geoms_to_soa(ov_geoms)
        # flavor='iso' so the empty-line WKB round-trips (the default flavor's empty does not)
        cols[new_column] = pa.array(shapely.to_wkb(ov_geoms, flavor="iso"), type=src_type)
        cols[soa_col] = arr
        kept += int(major.sum())
        node = arr
        while pa.types.is_list(node.type):
            node = node.values
        verts += len(node)
        nb = pa.record_batch(cols)
        if writer is None:
            for g in geo_lod.get("geometric_levels", []):  # cap the current top band
                if g.get("applicable_range", {}).get("max_scale") == 1e12:
                    g["applicable_range"]["max_scale"] = min_scale
            geo_lod.setdefault("geometric_levels", []).insert(0, {
                "column": new_column, "source_column": source_column, "method": "douglas_peucker",
                "method_params": {"tolerance": tolerance, "unit": "degrees"},
                "applicable_range": {"min_scale": min_scale, "max_scale": 1e12},
                "overview": {"classes": list(keep_classes), "class_column": class_column}})
            geo_lod.setdefault("gpu", {}).setdefault("soa", []).append({
                "column": soa_col, "source_column": new_column, "encoding": "geoarrow_separated_soa",
                "geometry_type": desc["geometry_type"], "dims": desc["dims"],
                "offset_levels": desc["offset_levels"]})
            md = {b"geo_lod": json.dumps(geo_lod).encode()}
            if geo:
                md[b"geo"] = geo
            schema = nb.schema.with_metadata(md)
            writer = pq.ParquetWriter(tmp, schema, compression="snappy")
        writer.write(pa.Table.from_batches([nb], schema=schema), row_group_size=batch_rows)
        done += rb.num_rows
        if progress and done % 200000 < batch_rows:
            progress(done, n)
    if writer is not None:
        writer.close()
    _splice_blobs(path, tmp, specs)
    os.replace(tmp, out_final)
    return {"out": out_final, "rows": n, "kept": kept, "vertices": verts,
            "column": new_column, "min_scale": min_scale}
