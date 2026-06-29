"""Post-write validation — the agreement invariants (writer spec §W11).

Splits checks into those guaranteed by construction and those verified by re-reading
the finished file.  Selection agreement is checked at the instance level (re-evaluate
each tier and compare the per-row mask), never as abstract semantic equivalence.
"""
from __future__ import annotations

import json

import numpy as np
import pyarrow.parquet as pq
import shapely

from . import metadata as meta_mod
from .index import framing, rtree_scale
from .scale import ScaleRange, validate_contiguous
from .selection import VIS_MAX, VIS_MIN


def validate_file(path: str) -> dict:
    failures: list[str] = []
    checks: dict[str, bool] = {}
    geo_lod = meta_mod.read_geo_lod(path)
    table = pq.read_table(path)
    with open(path, "rb") as fh:
        file_bytes = fh.read()

    def check(name: str, ok: bool, msg: str = "") -> None:
        checks[name] = ok
        if not ok:
            failures.append(f"{name}: {msg}")

    # 1. GeoParquet validity (re-read) ----------------------------------------------
    try:
        import geopandas as gpd
        gdf = gpd.read_parquet(path)
        primary = geo_lod["primary_column"]
        full_res = gdf.geometry.notna().all() and len(gdf) == table.num_rows
        check("geoparquet_validity", bool(full_res),
              f"{len(gdf)} rows read, primary notna={gdf.geometry.notna().all()}")
    except Exception as exc:  # noqa: BLE001
        check("geoparquet_validity", False, repr(exc))

    # 2. Scale contiguity (half-open, §4.7) -----------------------------------------
    try:
        sel_ranges = [ScaleRange.from_dict(s["applicable_range"]) for s in geo_lod["selection_levels"]]
        geo_ranges = [ScaleRange.from_dict(g["applicable_range"]) for g in geo_lod["geometric_levels"]]
        validate_contiguous(sel_ranges, axis="selection_levels")
        validate_contiguous(geo_ranges, axis="geometric_levels")
        check("scale_contiguity", True)
    except Exception as exc:  # noqa: BLE001
        check("scale_contiguity", False, repr(exc))

    # 3. Selection mask agreement (instance level, §6.3) ----------------------------
    try:
        ok = _selection_agreement(table, geo_lod)
        check("selection_mask_agreement", ok, "recomputed visibility != stamped columns")
    except Exception as exc:  # noqa: BLE001
        check("selection_mask_agreement", False, repr(exc))

    # 4. Index agreement (§7.6) ------------------------------------------------------
    try:
        ok = _index_agreement(table, geo_lod, file_bytes)
        check("index_agreement", ok, "rtree_scale leaves or queries disagree with data")
    except Exception as exc:  # noqa: BLE001
        check("index_agreement", False, repr(exc))

    # 5. Mapping-spec descriptor / conformance (M0, §8) ------------------------------
    from . import mapping as mapping_mod
    desc = geo_lod.get("descriptor")
    if desc is not None:  # if a descriptor is present it MUST be well-formed
        check("descriptor_valid", mapping_mod.descriptor_is_valid(desc),
              "descriptor missing bounds/scale_range/scale_binding/layers")
    stamped = geo_lod.get("conformance")
    computed = mapping_mod.conformance_class(geo_lod)
    if stamped is not None:  # stamped class MUST match what the metadata actually supports
        check("conformance_agreement", stamped == computed,
              f"stamped conformance {stamped!r} != computed {computed!r}")

    return {"ok": not failures, "failures": failures, "checks": checks, "conformance": computed}


def _selection_agreement(table, geo_lod) -> bool:
    import duckdb

    sel = geo_lod["selection_levels"]
    proc = geo_lod["processing"]["selection_bands"]
    n = table.num_rows
    vmin = table.column(VIS_MIN).to_numpy(zero_copy_only=False)
    vmax = table.column(VIS_MAX).to_numpy(zero_copy_only=False)
    if not sel:
        # Empty selection => all visible; vis_max is the finite sentinel (§4.7), not inf.
        from .scale import SENTINEL_MAX_SCALE
        return np.allclose(vmin, 0) and np.allclose(vmax, SENTINEL_MAX_SCALE)

    primary = geo_lod["primary_column"]
    bbox_col = list(json.loads(table.schema.metadata[b"geo"])["columns"][primary]["covering"]["bbox"]["xmin"])[0]
    drop = [c for c in (primary, bbox_col, VIS_MIN, VIS_MAX) if c in table.column_names]
    attrs = table.drop(drop).to_pandas()
    attrs["__rowid"] = np.arange(n)
    con = duckdb.connect()
    con.register("t", attrs)

    def eval_mask(where: str) -> np.ndarray:
        res = con.execute(
            f"SELECT __rowid, COALESCE(({where}), FALSE)::BOOLEAN AS m FROM t ORDER BY __rowid"
        ).fetchnumpy()
        m = np.zeros(n, bool)
        m[res["__rowid"]] = np.asarray(res["m"], bool)
        return m

    # Pair each selection_level with its receipt entry (the EXECUTED query — defined for
    # every tier incl. authored_in="columns", where it is the bare column reference).
    pairs = sorted(zip(sel, proc), key=lambda sp: sp[0]["applicable_range"]["min_scale"])
    mins = np.array([s["applicable_range"]["min_scale"] for s, _ in pairs], float)
    maxs = np.array([s["applicable_range"]["max_scale"] for s, _ in pairs], float)
    masks = np.zeros((n, len(pairs)), bool)
    for j, (s, pb) in enumerate(pairs):
        masks[:, j] = eval_mask(pb["executed_sql"])
        # Tier-2 <-> Tier-3 agreement: if both AST and SQL present they must agree (§6.3).
        if s.get("predicate_ast") is not None and s.get("predicate_sql") is not None:
            if not np.array_equal(masks[:, j], eval_mask(_ast_sql(s["predicate_ast"]))):
                con.close()
                return False
    con.close()

    any_m = masks.any(axis=1)
    first = np.argmax(masks, axis=1)
    last = masks.shape[1] - 1 - np.argmax(masks[:, ::-1], axis=1)
    exp_min = np.zeros(n)
    exp_max = np.zeros(n)
    exp_min[any_m] = mins[first[any_m]]
    exp_max[any_m] = maxs[last[any_m]]
    return np.allclose(exp_min, vmin) and np.allclose(exp_max, vmax)


def _ast_sql(ast):
    from .predicates import ast_to_sql
    return ast_to_sql(ast) if ast else None


def _index_agreement(table, geo_lod, file_bytes) -> bool:
    desc = next((d for d in geo_lod.get("indexes", []) if d["kind"] == "rtree_scale"), None)
    if desc is None:
        return True
    primary = geo_lod["primary_column"]
    bbox_col = list(json.loads(table.schema.metadata[b"geo"])["columns"][primary]["covering"]["bbox"]["xmin"])[0]
    st = table.column(bbox_col).combine_chunks()
    bounds = np.column_stack([
        st.field("xmin").to_numpy(zero_copy_only=False),
        st.field("ymin").to_numpy(zero_copy_only=False),
        st.field("xmax").to_numpy(zero_copy_only=False),
        st.field("ymax").to_numpy(zero_copy_only=False),
    ])
    scales = np.column_stack([
        table.column(VIS_MIN).to_numpy(zero_copy_only=False),
        table.column(VIS_MAX).to_numpy(zero_copy_only=False),
    ])
    blob = framing.extract_blob(file_bytes, desc["footer_offset"], desc["length"])
    _, payload = framing.parse_blob(blob)
    tree = rtree_scale.parse(payload)
    leaves = tree.levels[0]
    if not (np.allclose(leaves[:, 0:4], bounds) and np.allclose(leaves[:, 4:6], scales, equal_nan=True)):
        return False
    # Parity on a handful of deterministic queries.
    if len(bounds) == 0:
        return True
    gx0, gy0 = bounds[:, 0].min(), bounds[:, 1].min()
    gx1, gy1 = bounds[:, 2].max(), bounds[:, 3].max()
    midx, midy = (gx0 + gx1) / 2, (gy0 + gy1) / 2
    finite = scales[:, 1][np.isfinite(scales[:, 1])]
    test_scales = [1.0]
    if finite.size:
        test_scales += [float(np.median(finite)), float(finite.max() - 1)]
    boxes = [(gx0, gy0, gx1, gy1), (gx0, gy0, midx, midy), (midx, midy, gx1, gy1)]
    for box in boxes:
        for s in test_scales:
            got = rtree_scale.query(tree, box, s)
            exp = rtree_scale.brute_force(bounds, scales, box, s)
            if got != exp:
                return False
    return True
