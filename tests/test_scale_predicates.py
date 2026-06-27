import pytest

from geoparquet_lod.scale import ContiguityError, ScaleRange, select_range, validate_contiguous
from geoparquet_lod.predicates import ast_to_sql, sql_to_ast


# ----------------------------------------------------------------- half-open scale ranges
def test_half_open_membership():
    r = ScaleRange(100000, 1000000)
    assert r.contains(100000)          # min inclusive
    assert not r.contains(1000000)     # max exclusive
    assert r.contains(500000)


def test_shared_boundary_owned_by_coarser_band():
    fine = ScaleRange(10000, 100000)
    coarse = ScaleRange(100000, 1000000)
    ranges = [coarse, fine]
    # Boundary 100000 belongs to the coarser band (its min_scale), not the finer.
    assert select_range([fine, coarse], 100000) == 1
    assert fine.contains(100000) is False
    assert coarse.contains(100000) is True


def test_contiguous_touching_is_valid():
    ranges = [ScaleRange(100000, 1e12), ScaleRange(10000, 100000), ScaleRange(1, 10000)]
    ordered = validate_contiguous(ranges, axis="x")
    assert [r.min_scale for r in ordered] == [1, 10000, 100000]


def test_overlap_rejected():
    with pytest.raises(ContiguityError, match="overlap"):
        validate_contiguous([ScaleRange(1, 100001), ScaleRange(100000, 1e12)], axis="x")


def test_interior_gap_rejected():
    with pytest.raises(ContiguityError, match="gap"):
        validate_contiguous([ScaleRange(1, 9000), ScaleRange(10000, 1e12)], axis="x")


# ----------------------------------------------------------------- predicate round-trips
def test_ast_to_sql_in():
    ast = {"op": "in", "column": "type", "values": ["a", "b"]}
    assert ast_to_sql(ast) == "(\"type\" IN ('a', 'b'))"


def test_sql_to_ast_in_roundtrip():
    cols = {"type"}
    ast = sql_to_ast("type IN ('highway.motorway','highway.primary')", cols)
    assert ast == {"op": "in", "column": "type", "values": ["highway.motorway", "highway.primary"]}


def test_sql_to_ast_compound():
    cols = {"element", "type"}
    ast = sql_to_ast("element IN ('edge','node') AND type <> 'service'", cols)
    assert ast["op"] == "and"
    assert {a["op"] for a in ast["args"]} == {"in", "ne"}


def test_sql_to_ast_out_of_grammar_returns_none():
    # functions / computed expressions are outside the AST grammar (§6.5)
    assert sql_to_ast("length(type) > 3", {"type"}) is None


def test_sql_to_ast_unknown_column_returns_none():
    assert sql_to_ast("missing = 1", {"type"}) is None
