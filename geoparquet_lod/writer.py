"""GP-LOD writer — the normative pipeline (writer spec §W3).

Promotes an ordinary vector source into a GeoParquet-LOD file: order -> row groups ->
bbox covering -> selection stamping -> geometric levels -> assemble -> write ->
embed index -> emit metadata + receipt -> validate.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import shapely
from pyproj import CRS, Transformer

from . import metadata as meta_mod
from . import cells
from . import gpu_geometry as gpu_geometry_mod
from . import mapping as mapping_mod
from . import receipt as receipt_mod
from . import soa as soa_mod
from . import tess_mesh as tess_mesh_mod
from .bbox import compute_bounds, covering_struct_array
from .config import WriterConfig
from .geometric import generalize
from .index import builders as index_builders
from .index import framing
from .index import tile_pyramid as tile_pyramid_mod
from .ordering import _representative_points, order_indices
from .selection import VIS_MAX, VIS_MIN, stamp_visibility

WRITER_NAME = "geoparquet-lod-py 0.1.1"


@dataclass
class WriteResult:
    path: str
    n_rows: int
    geo_lod: dict
    receipt: dict


def _reproject(geoms: np.ndarray, src: str, dst: str) -> np.ndarray:
    if CRS.from_user_input(src) == CRS.from_user_input(dst):
        return geoms
    t = Transformer.from_crs(src, dst, always_xy=True)

    def fn(coords):
        x, y = t.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y])

    return shapely.transform(geoms, fn)


def _load_input(src):
    """Return (geoms, attrs_df, input_crs, fmt, input_path)."""
    import pandas as pd

    if hasattr(src, "geometry") and hasattr(src, "to_crs"):  # GeoDataFrame
        geoms = np.asarray(src.geometry.values)
        attrs = pd.DataFrame(src.drop(columns=src.geometry.name)).reset_index(drop=True)
        crs = str(src.crs) if src.crs else "EPSG:4326"
        return geoms, attrs, crs, "geodataframe", None

    path = str(src)
    if path.endswith((".parquet", ".geoparquet")):
        table = pq.read_table(path)
        geo = json.loads((table.schema.metadata or {})[b"geo"])
        primary = geo["primary_column"]
        crs = _crs_from_geo(geo, primary)
        wkb = table.column(primary).to_numpy(zero_copy_only=False)
        geoms = shapely.from_wkb(wkb)
        attrs = table.drop([primary]).to_pandas()
        return geoms, attrs, crs, "geoparquet", path

    import geopandas as gpd  # optional, for shapefile/gpkg/geojson/etc.
    gdf = gpd.read_file(path)
    geoms = np.asarray(gdf.geometry.values)
    attrs = pd.DataFrame(gdf.drop(columns=gdf.geometry.name)).reset_index(drop=True)
    crs = str(gdf.crs) if gdf.crs else "EPSG:4326"
    return geoms, attrs, crs, path.split(".")[-1], path


def _crs_from_geo(geo: dict, primary: str) -> str:
    col = geo["columns"][primary]
    crs = col.get("crs")
    if crs is None:
        return "OGC:CRS84"
    return CRS.from_json_dict(crs).to_string() if isinstance(crs, dict) else str(crs)


def write(src, config: WriterConfig | dict, output_path: str, *, validate: bool = True) -> WriteResult:
    if isinstance(config, dict):
        config = WriterConfig.from_dict(config)
    out = config.output

    # 1. Load -------------------------------------------------------------------------
    geoms_in, attrs, input_crs, fmt, input_path = _load_input(src)
    n = len(geoms_in)

    # 2. Fingerprint (full read of input) ---------------------------------------------
    if config.fingerprint.scope == "input_file" and input_path:
        fp = receipt_mod.fingerprint(scope="input_file", input_path=input_path)
    else:
        fp = receipt_mod.fingerprint(scope="canonical_geometry", geoms=geoms_in, attrs=attrs)

    # 3. Validate config --------------------------------------------------------------
    config.validate(set(attrs.columns))

    # 4. Reproject --------------------------------------------------------------------
    primary_canon = _reproject(geoms_in, input_crs, out.canonical_crs)
    has_levels = bool(config.geometric_levels)
    work_simpl = (
        _reproject(geoms_in, input_crs, config.simplification_crs) if has_levels else None
    )

    # 5. Order ------------------------------------------------------------------------
    # DGGS curves (geohash/s2/h3) order by a cell id and need lon/lat — reproject to 4326
    # (a no-op when canonical_crs is already 4326).  Hilbert/Morton order in canonical_crs.
    order_geoms = primary_canon
    if config.ordering.curve in ("geohash", "s2", "h3"):
        order_geoms = _reproject(primary_canon, out.canonical_crs, "EPSG:4326")
    order = order_indices(order_geoms, config.ordering.curve, config.ordering.sort_point,
                          engine=config.ordering.engine,
                          params={"resolution": config.ordering.resolution})
    primary_canon = primary_canon[order]
    attrs = attrs.iloc[order].reset_index(drop=True)
    if work_simpl is not None:
        work_simpl = work_simpl[order]

    # 6. Row-group plan (deterministic) -----------------------------------------------
    rgs = out.row_group_rows
    num_groups = max(1, math.ceil(n / rgs)) if n else 1
    rows_per_group = [rgs] * (num_groups - 1) + [n - rgs * (num_groups - 1)] if n else [0]

    # 7. Bbox covering (canonical_crs) ------------------------------------------------
    bounds = compute_bounds(primary_canon)

    # 8. Selection stamping -----------------------------------------------------------
    sel = stamp_visibility(attrs, config.selection_bands, mode=config.mode)
    substitutions: list[dict] = list(sel.substitutions)

    # 9. Geometric levels -------------------------------------------------------------
    level_columns: dict[str, np.ndarray] = {}
    levels_built: list[dict] = []
    levels_meta: list[dict] = []
    # M2: keep the geometry objects (per column) so we can also emit struct-of-arrays columns.
    soa_sources: dict[str, np.ndarray] = {out.primary_column: primary_canon} if out.gpu_soa else {}
    for lvl in config.geometric_levels:
        gen = generalize(work_simpl, lvl.method, lvl.method_params, mode=config.mode)
        canon = _reproject(gen.geoms, config.simplification_crs, out.canonical_crs)
        level_columns[lvl.column] = shapely.to_wkb(canon)
        if out.gpu_soa:
            soa_sources[lvl.column] = canon
        if gen.method != lvl.method:
            substitutions.append({
                "requested": lvl.method, "substituted": gen.method,
                "reason": "backend unavailable (best_effort, §8.4)",
            })
        levels_built.append({
            "column": lvl.column, "method": gen.method, "backend": gen.backend,
            "tolerance_crs_units": gen.tolerance_crs_units,
            "input_avg_vertices": round(gen.input_avg_vertices, 3),
            "output_avg_vertices": round(gen.output_avg_vertices, 3),
        })
        levels_meta.append({
            "column": lvl.column, "source_column": out.primary_column,
            "method": gen.method, "method_params": lvl.method_params,
            "applicable_range": lvl.range.as_dict(), "backend": gen.backend,
        })

    # 10. Assemble table --------------------------------------------------------------
    cols: dict[str, pa.Array] = {out.primary_column: pa.array(shapely.to_wkb(primary_canon), pa.binary())}
    for c in attrs.columns:
        cols[c] = pa.Array.from_pandas(attrs[c])
    cols[out.bbox_column] = covering_struct_array(bounds, out.bbox_column)
    cols[VIS_MIN] = pa.array(sel.vis_min, pa.float64())
    cols[VIS_MAX] = pa.array(sel.vis_max, pa.float64())
    for name, wkb in level_columns.items():
        cols[name] = pa.array(wkb, pa.binary())

    # 10.4 GPU-ready struct-of-arrays geometry columns (M2; optional, unaware reader ignores) -
    gpu_soa_meta: list[dict] = []
    for gname2, gobjs in soa_sources.items():
        try:
            arr, sdesc = soa_mod.geoms_to_soa(gobjs)
        except Exception as exc:  # noqa: BLE001
            if config.mode == "strict":
                raise
            substitutions.append({"requested": f"soa:{gname2}", "substituted": "omitted",
                                  "reason": f"SoA encode failed (best_effort, §8.4): {exc!r}"})
            continue
        soa_col = gname2 + soa_mod.SOA_SUFFIX
        cols[soa_col] = arr
        gpu_soa_meta.append({"column": soa_col, "source_column": gname2, **sdesc})

    # 10.5 DGGS cell-id columns (plain uint64 columns; unaware readers ignore them) ----
    dggs_meta: list[dict] = []
    if config.cell_columns:
        g4326 = _reproject(primary_canon, out.canonical_crs, "EPSG:4326")
        clon, clat = _representative_points(g4326, "centroid")
        for cc in config.cell_columns:
            try:
                ids, eng, desc = cells.encode(cc.system, clon, clat, cc.resolution, cc.engine)
            except KeyError as e:
                if config.mode == "strict":
                    raise
                substitutions.append({"requested": f"cell:{cc.system}", "substituted": "omitted",
                                      "reason": f"no DGGS engine (best_effort, §8.4): {e}"})
                continue
            cols[cc.column] = pa.array(ids, pa.uint64())
            dggs_meta.append({"column": cc.column, "system": cc.system,
                              "resolution": cc.resolution, "engine": eng, "backend": desc})
    table = pa.table(cols)

    # 11. Build footer-external blobs (index + GPU geometry) --------------------------
    # All GPLD blobs are concatenated before the footer; footer_offset/length is computed over
    # them in append order (must match framing.embed_blobs). Index descriptors go to
    # geo_lod.indexes; gpu_geometry / tess_mesh descriptors go to geo_lod.gpu.
    scales = np.column_stack([sel.vis_min, sel.vis_max])
    blobs: list[bytes] = []
    descs_in_order: list[dict] = []      # parallel to `blobs`; patched with footer_offset/length
    index_descriptors: list[dict] = []
    gpu_descriptors: list[dict] = []
    indexes_built: list[dict] = []
    for idx in config.indexes:
        try:
            blob, params, entries, eng = index_builders.build(
                idx.kind, bounds, scales, idx.params, engine=idx.engine)
        except KeyError:
            if config.mode == "strict":
                raise framing_missing(idx.kind)
            substitutions.append({"requested": idx.kind, "substituted": "omitted",
                                  "reason": "no builder for index kind (best_effort, §W7.4)"})
            continue
        d = {"kind": idx.kind, "params": params}
        blobs.append(blob); descs_in_order.append(d); index_descriptors.append(d)
        indexes_built.append({"kind": idx.kind, "entries": int(entries), "engine": eng})

    if out.gpu_quantize and n:            # M5 — quantized int32 SoA geometry blob (kind 16)
        gblob, gdesc = gpu_geometry_mod.build(primary_canon, bits=out.gpu_quantize_bits)
        gdesc["source_column"] = out.primary_column
        blobs.append(gblob); descs_in_order.append(gdesc); gpu_descriptors.append(gdesc)

    if out.gpu_tessellate and n:          # M7 — pre-tessellated polygon meshes (kind 17)
        try:
            mblob, mdesc = tess_mesh_mod.build(primary_canon)
            mdesc["source_column"] = out.primary_column
            blobs.append(mblob); descs_in_order.append(mdesc); gpu_descriptors.append(mdesc)
        except tess_mesh_mod.NotPolygonal:
            if config.mode == "strict":
                raise
            substitutions.append({"requested": "tess_mesh", "substituted": "omitted",
                                  "reason": "tessellation needs (Multi)Polygon geometry (best_effort, §8.4)"})

    tile_descriptor: dict | None = None
    if out.tile_pyramid and n:            # M4 — {z}/{x}/{y} -> row-group directory (kind 18)
        rg_starts = np.cumsum([0] + rows_per_group)
        per_rg = np.empty((num_groups, 6))
        for i in range(num_groups):
            a, b = int(rg_starts[i]), int(rg_starts[i + 1])
            bb, sc = bounds[a:b], scales[a:b]
            per_rg[i] = [bb[:, 0].min(), bb[:, 1].min(), bb[:, 2].max(), bb[:, 3].max(),
                         sc[:, 0].min(), sc[:, 1].max()]
        ext = [float(bounds[:, 0].min()), float(bounds[:, 1].min()),
               float(bounds[:, 2].max()), float(bounds[:, 3].max())]
        mnz = max(0, math.floor(mapping_mod.zoom_at_scale(float(scales[:, 1].max()))))
        # Cap the directory depth: a precomputed tile→row-group map densifies at high zoom; beyond
        # `maxzoom` the reader falls back to ordinary bbox+scale row-group pruning (configurable).
        mxz = min(math.ceil(mapping_mod.zoom_at_scale(float(scales[:, 0].min()))),
                  mnz + int(out.tile_pyramid_max_depth), 24)
        tblob, tile_descriptor = tile_pyramid_mod.build(per_rg, ext, minzoom=mnz, maxzoom=mxz)
        blobs.append(tblob); descs_in_order.append(tile_descriptor)

    total = sum(len(b) for b in blobs)
    consumed = 0
    for desc, blob in zip(descs_in_order, blobs):
        desc["footer_offset"] = total - consumed
        desc["length"] = len(blob)
        consumed += len(blob)

    # 12. Metadata + receipt ----------------------------------------------------------
    selection_levels_meta = [{
        "applicable_range": br.band.range.as_dict(),
        "visibility_columns": {"min": VIS_MIN, "max": VIS_MAX},
        "predicate_ast": br.predicate_ast,
        "predicate_sql": br.predicate_sql,
        "authored_in": br.band.authored_in,
    } for br in sel.bands]

    written_at = receipt_mod.now_iso()
    processing = receipt_mod.build_processing(
        writer=WRITER_NAME, mode=config.mode,
        source={"format": fmt, "path_hint": input_path or "(in-memory)",
                "input_rows": int(n), "input_crs": input_crs, "fingerprint": fp},
        ordering_applied={"curve": config.ordering.curve, "sort_point": config.ordering.sort_point,
                          "engine": config.ordering.engine, "resolution": config.ordering.resolution,
                          "row_groups_written": num_groups, "rows_per_group": rows_per_group},
        simplification_crs=config.simplification_crs if has_levels else None,
        selection_bands=[{
            "applicable_range": br.band.range.as_dict(),
            "executed_sql": br.executed_sql, "matched_rows": br.matched_rows,
            "engine": sel.engine,
        } for br in sel.bands],
        geometric_levels_built=levels_built,
        indexes_built=indexes_built,
        substitutions=substitutions,
        written_at=written_at,
    )

    geo = meta_mod.build_geo(out.primary_column, out.canonical_crs, out.bbox_column,
                             list(level_columns))
    geo_lod = meta_mod.build_geo_lod(
        primary=out.primary_column, canonical_crs=out.canonical_crs,
        ordering={"curve": config.ordering.curve, "sort_point": config.ordering.sort_point,
                  "engine": config.ordering.engine, "resolution": config.ordering.resolution,
                  "row_group_rows": rgs},
        geometric_levels=levels_meta, selection_levels=selection_levels_meta,
        indexes=index_descriptors, processing=processing, dggs=dggs_meta,
    )

    # 12.5 Mapping-spec layer (M0): self-describing descriptor + conformance class --------
    extent = ([float(bounds[:, 0].min()), float(bounds[:, 1].min()),
               float(bounds[:, 2].max()), float(bounds[:, 3].max())] if n else [0.0, 0.0, 0.0, 0.0])
    gtype = str(shapely.get_type_id(primary_canon[0])) if n else None
    gname = {0: "Point", 1: "LineString", 2: "LinearRing", 3: "Polygon",
             4: "MultiPoint", 5: "MultiLineString", 6: "MultiPolygon", 7: "GeometryCollection"}
    info = {
        **(config.descriptor or {}),
        "geometry_type": gname.get(int(gtype)) if gtype is not None else None,
        "fields": {c: str(table.schema.field(c).type) for c in attrs.columns},
    }
    geo_lod["descriptor"] = mapping_mod.build_descriptor(geo_lod, extent, info=info)
    geo_lod["conformance"] = mapping_mod.conformance_class(geo_lod)

    # M1 — fast Parquet-native page encodings. DELTA_BINARY_PACKED on the (sorted-ish) uint64 DGGS
    # cell ids; the visibility floats stay DICTIONARY-encoded — only a handful of distinct scale
    # values, so it compresses hard AND stays decodable by the WASM reader's arrow2 (which does not
    # support BYTE_STREAM_SPLIT, and the reader decodes vis_min/max for Tier-1 selection).
    _names = set(table.schema.names)
    col_encoding = {c.column: "DELTA_BINARY_PACKED" for c in config.cell_columns if c.column in _names}
    if col_encoding:
        geo_lod["encodings"] = {"attribute_streams": col_encoding}
    if gpu_soa_meta or gpu_descriptors:   # M2/M5/M7: declare GPU-ready geometry encodings
        gpu_block: dict = {}
        if gpu_soa_meta:
            gpu_block["soa"] = gpu_soa_meta
        if gpu_descriptors:
            gpu_block["blobs"] = gpu_descriptors
        geo_lod["gpu"] = gpu_block
    if tile_descriptor:                   # M4: declare the tile directory
        geo_lod["tiles"] = tile_descriptor

    table = meta_mod.attach_metadata(table, geo, geo_lod)

    # 13. Write Parquet, then splice index blobs before the footer --------------------
    # M1 — fast Parquet-native page encodings on the hot Tier-1 columns. These are standard
    # Parquet encodings an unaware reader decodes natively (no format change): BYTE_STREAM_SPLIT
    # for the float visibility columns, DELTA_BINARY_PACKED for the (sorted-ish) uint64 DGGS cell
    # ids; dictionary stays on everything else.
    buf = pa.BufferOutputStream()
    _comp = None if out.compression in ("none", None) else out.compression
    try:
        pq.write_table(table, buf, row_group_size=rgs, compression=_comp,
                       column_encoding=col_encoding or None,
                       use_dictionary=[n for n in table.schema.names if n not in col_encoding])
    except (pa.lib.ArrowNotImplementedError, ValueError, OSError):
        buf = pa.BufferOutputStream()                          # fall back to a plain write
        pq.write_table(table, buf, row_group_size=rgs, compression=_comp)
    parquet_bytes = buf.getvalue().to_pybytes()
    final_bytes, embed_descs = framing.embed_blobs(parquet_bytes, blobs)
    # sanity: embedded descriptors must match what we wrote into geo_lod
    for d, e in zip(index_descriptors, embed_descs):
        assert d["footer_offset"] == e["footer_offset"] and d["length"] == e["length"]

    with open(output_path, "wb") as fh:
        fh.write(final_bytes)

    result = WriteResult(output_path, int(n), geo_lod, processing)

    # 14. Post-write validation (§W11) ------------------------------------------------
    if validate:
        from .validate import validate_file
        report = validate_file(output_path)
        if not report["ok"]:
            raise ValueError(f"post-write validation failed: {report['failures']}")
    return result


def framing_missing(kind: str) -> Exception:
    return RuntimeError(
        f"no builder for index kind {kind!r} (strict mode fails loud, §W7.4/§8.4). "
        f"Supported: rtree_scale. Use mode=best_effort to omit it."
    )
