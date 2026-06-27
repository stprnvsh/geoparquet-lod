"""Semantic LOD (selection) — visibility stamping and the three-tier ladder (§6, §W6).

For each band the writer obtains a per-row match mask (executing SQL/AST in DuckDB or
reading a precomputed boolean column), then aggregates across bands into the single
half-open Tier-1 interval ``[vis_min_scale, vis_max_scale)`` per row (§6.3).  The
per-row matched-band contiguity precondition is enforced: strict mode fails on a
non-contiguous row; best_effort writes the convex interval and counts the over-
inclusion (§6.3, §8.4).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import duckdb
import numpy as np
import pandas as pd

from .config import SelectionBand
from .predicates import ast_to_sql, sql_to_ast, validate_ast
from .scale import SENTINEL_MAX_SCALE

VIS_MIN = "vis_min_scale"
VIS_MAX = "vis_max_scale"


class NonContiguousVisibilityError(ValueError):
    """A row matches a non-contiguous set of bands (strict mode, §6.3)."""


@dataclass
class BandResult:
    band: SelectionBand
    executed_sql: str | None
    predicate_sql: str | None
    predicate_ast: dict | None
    matched_rows: int


@dataclass
class SelectionResult:
    vis_min: np.ndarray
    vis_max: np.ndarray
    bands: list[BandResult]
    substitutions: list[dict] = field(default_factory=list)
    engine: str = ""


def _band_mask(con, band: SelectionBand, columns: set[str], n: int) -> tuple[np.ndarray, str | None, str | None, dict | None]:
    """Return (mask, executed_sql, predicate_sql, predicate_ast) for one band."""
    if band.authored_in == "columns":
        # Tier-1 supplied directly; AST and SQL are null (§6.3).
        res = con.execute(
            f'SELECT __rowid, COALESCE("{band.columns}", FALSE)::BOOLEAN AS m FROM t ORDER BY __rowid'
        ).fetchnumpy()
        mask = np.zeros(n, dtype=bool)
        mask[res["__rowid"]] = np.asarray(res["m"], dtype=bool)
        return mask, f'"{band.columns}"', None, None

    if band.authored_in == "ast":
        validate_ast(band.ast, columns)
        where = ast_to_sql(band.ast)
        predicate_sql, predicate_ast = where, band.ast
    else:  # sql
        where = band.sql
        predicate_sql = band.sql
        predicate_ast = sql_to_ast(band.sql, columns)  # best-effort (§6.5)

    res = con.execute(
        f"SELECT __rowid, COALESCE(({where}), FALSE)::BOOLEAN AS m FROM t ORDER BY __rowid"
    ).fetchnumpy()
    mask = np.zeros(n, dtype=bool)
    mask[res["__rowid"]] = np.asarray(res["m"], dtype=bool)
    return mask, where, predicate_sql, predicate_ast


def stamp_visibility(attrs: pd.DataFrame, bands: list[SelectionBand], *, mode: str) -> SelectionResult:
    """Execute every band and stamp the Tier-1 visibility columns (§6.3)."""
    n = len(attrs)
    if not bands:
        # Empty selection_levels => all features visible at all scales (§4.1).
        # vis_max MUST be a finite sentinel, not infinity (§4.7), so Tier-1 numeric
        # column-statistics pruning keeps working.
        return SelectionResult(
            vis_min=np.zeros(n), vis_max=np.full(n, SENTINEL_MAX_SCALE), bands=[], engine=_engine()
        )

    # Sort bands fine -> coarse (ascending min_scale).  After contiguity validation,
    # max_scale is ascending too, so vis_min = min over matched, vis_max = max over matched.
    order = sorted(range(len(bands)), key=lambda i: bands[i].range.min_scale)
    sb = [bands[i] for i in order]
    mins = np.array([b.range.min_scale for b in sb], dtype=float)
    maxs = np.array([b.range.max_scale for b in sb], dtype=float)

    columns = set(attrs.columns)
    df = attrs.copy()
    df["__rowid"] = np.arange(n, dtype=np.int64)
    con = duckdb.connect()
    con.register("t", df)

    band_results: list[BandResult] = []
    mask_cols = np.zeros((n, len(sb)), dtype=bool)
    for j, band in enumerate(sb):
        mask, executed, psql, past = _band_mask(con, band, columns, n)
        mask_cols[:, j] = mask
        band_results.append(BandResult(band, executed, psql, past, int(mask.sum())))
    con.close()

    matched_any = mask_cols.any(axis=1)
    first = np.argmax(mask_cols, axis=1)
    last = mask_cols.shape[1] - 1 - np.argmax(mask_cols[:, ::-1], axis=1)
    count = mask_cols.sum(axis=1)
    # Contiguity: matched indices form a run iff (last-first+1) == count.
    contiguous = (~matched_any) | ((last - first + 1) == count)

    vis_min = np.zeros(n)
    vis_max = np.zeros(n)
    vis_min[matched_any] = mins[first[matched_any]]
    vis_max[matched_any] = maxs[last[matched_any]]

    substitutions: list[dict] = []
    bad = np.where(~contiguous)[0]
    if bad.size:
        if mode == "strict":
            raise NonContiguousVisibilityError(
                f"{bad.size} row(s) match a non-contiguous set of scale bands "
                f"(e.g. row {int(bad[0])}); a single Tier-1 interval cannot represent "
                f"them. Fix the selection rules or use mode=best_effort (§6.3)."
            )
        # best_effort: convex interval already written; quantify over-inclusion per band.
        for j, band in enumerate(sb):
            within = (first <= j) & (j <= last) & matched_any
            over = within & ~mask_cols[:, j]
            cnt = int(over.sum())
            if cnt:
                substitutions.append({
                    "requested": "exact band visibility",
                    "substituted": "convex [min,max) interval",
                    "reason": "non-contiguous matched bands (§6.3)",
                    "band": band.range.as_dict(),
                    "over_included_rows": cnt,
                })

    # Restore band order to config order for metadata stability.
    by_config = {id(sb[j]): band_results[j] for j in range(len(sb))}
    ordered_results = [by_config[id(bands[i])] for i in range(len(bands))]
    return SelectionResult(vis_min, vis_max, ordered_results, substitutions, _engine())


def _engine() -> str:
    return f"duckdb {duckdb.__version__}"
