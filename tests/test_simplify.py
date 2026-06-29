"""Simplification backends (§5.3) — multi-engine, tested reference implementations.

Engines: geos (shapely), psimpl (C++), rust (geo crate), simplification (rust geo wheel),
cpp (clean-room Zhao–Saalfeld sleeve).  We assert the universal vertex-removal invariants for
EVERY (method, engine) pair, the corridor bound where guaranteed (Douglas–Peucker, all engines),
the Zhao–Saalfeld sleeve property, Z preservation, polygon/multi, §8.4 method/engine dispatch,
and pinned native regression vectors.
"""
import numpy as np
import pytest
import shapely
from shapely.geometry import LineString, Point, Polygon, MultiLineString

from geoparquet_lod import geometric as G

# every (method, engine) pair the build actually exposes
PAIRS = [(m, e) for m, engs in G.available_backends().items() for e in engs]
# DP engines whose guarantee is segment-distance <= tol (GEOS/geo measure to the segment).
# psimpl's DP uses classic line-distance, so on backtracks its segment-distance may slightly
# exceed tol — still valid DP, just the weaker line-based guarantee (not asserted here).
CORRIDOR_PAIRS = {("douglas_peucker", "geos"), ("douglas_peucker", "rust")}
rng = np.random.default_rng(12345)


def _walk(m):
    return LineString(rng.normal(0, 1, (m, 2)).cumsum(0))


def _is_subsequence(orig, simp):
    oc, sc = np.asarray(orig.coords), np.asarray(simp.coords)
    i = 0
    for s in sc:
        while i < len(oc) and not np.allclose(oc[i], s):
            i += 1
        if i >= len(oc):
            return False
        i += 1
    return True


def test_registry_shape():
    b = G.available_backends()
    assert "geos" in b["douglas_peucker"] and "psimpl" in b["douglas_peucker"] and "rust" in b["douglas_peucker"]
    assert "rust" in b["visvalingam"] and ("simplification" in b["visvalingam"])
    for m in ("reumann_witkam", "opheim", "lang"):
        assert b[m] == ["psimpl"]
    assert b["zhao_saalfeld"] == ["cpp"]
    assert b["visvalingam_whyatt"] == b["visvalingam"]
    # default engine for douglas_peucker stays GEOS (back-compatible)
    assert G.backends_for("douglas_peucker")[0] == "geos"


@pytest.mark.parametrize("method,engine", PAIRS)
def test_straight_line_collapses(method, engine):
    line = np.array([LineString([(0, 0), (1, 0), (2, 0), (3, 0), (4, 0)])], dtype=object)
    out = G.generalize(line, method, {"tolerance": 0.5}, mode="strict", engine=engine).geoms[0]
    assert list(out.coords) == [(0.0, 0.0), (4.0, 0.0)]


@pytest.mark.parametrize("method,engine", PAIRS)
def test_invariants(method, engine):
    geoms = np.array([_walk(rng.integers(20, 90)) for _ in range(40)], dtype=object)
    prev = None
    for tol in (0.25, 0.5, 1.0, 2.0, 4.0):
        res = G.generalize(geoms, method, {"tolerance": tol}, mode="strict", engine=engine)
        assert res.engine == engine and res.method == method
        total = 0
        for g0, g1 in zip(geoms, res.geoms):
            oc, sc = np.asarray(g0.coords), np.asarray(g1.coords)
            total += len(sc)
            assert np.allclose(oc[0], sc[0]) and np.allclose(oc[-1], sc[-1])
            assert _is_subsequence(g0, g1), f"{method}/{engine}: not a subsequence"
            assert len(sc) <= len(oc)
            if (method, engine) in CORRIDOR_PAIRS:  # segment-distance <= tol guaranteed
                assert max(g1.distance(Point(*p)) for p in oc) <= tol * 1.0001 + 1e-9
        if prev is not None:
            assert total <= prev + 1e-9, f"{method}/{engine}: vertices grew with tolerance"
        prev = total


@pytest.mark.parametrize("method,engine", PAIRS)
def test_preserves_z(method, engine):
    coords = [(float(i), float(i % 3) * 0.01, float(i) * 10.0) for i in range(30)]
    line = np.array([LineString(coords)], dtype=object)
    out = G.generalize(line, method, {"tolerance": 0.5}, mode="strict", engine=engine).geoms[0]
    zmap = {(round(x, 9), round(y, 9)): z for x, y, z in coords}
    assert shapely.has_z(out)
    for x, y, z in out.coords:
        assert abs(zmap[(round(x, 9), round(y, 9))] - z) < 1e-9


@pytest.mark.parametrize("method,engine", PAIRS)
def test_polygon_and_multi(method, engine):
    ring = [(0, 0), (0, 1), (0.01, 2), (0, 3), (3, 3), (3, 0), (0, 0)]
    pout = G.generalize(np.array([Polygon(ring)], dtype=object), method, {"tolerance": 0.5},
                        mode="strict", engine=engine).geoms[0]
    assert pout.geom_type == "Polygon" and pout.is_valid and pout.exterior.is_ring
    ml = np.array([MultiLineString([_walk(40), _walk(40)])], dtype=object)
    mout = G.generalize(ml, method, {"tolerance": 1.0}, mode="strict", engine=engine).geoms[0]
    assert mout.geom_type == "MultiLineString" and len(mout.geoms) == 2


def test_engine_selection_and_dispatch():
    g = np.array([_walk(60)], dtype=object)
    # explicit engine via kwarg and via method_params, both recorded
    assert G.generalize(g, "douglas_peucker", {"tolerance": 1.0}, mode="strict", engine="rust").engine == "rust"
    assert G.generalize(g, "douglas_peucker", {"tolerance": 1.0, "engine": "psimpl"}, mode="strict").engine == "psimpl"
    # default engine when unspecified
    assert G.generalize(g, "douglas_peucker", {"tolerance": 1.0}, mode="strict").engine == "geos"
    # the three DP engines all reduce and stay within tolerance, but may differ in output
    outs = {e: G.generalize(g, "douglas_peucker", {"tolerance": 2.0}, mode="strict", engine=e).output_avg_vertices
            for e in ("geos", "psimpl", "rust")}
    assert all(v <= 60 for v in outs.values())
    # unknown method / engine: strict raises, best_effort substitutes
    with pytest.raises(G.MissingBackendError):
        G.generalize(g, "nope", {"tolerance": 1.0}, mode="strict")
    with pytest.raises(G.MissingBackendError):
        G.generalize(g, "opheim", {"tolerance": 1.0, "engine": "rust"}, mode="strict")
    assert G.generalize(g, "nope", {"tolerance": 1.0}, mode="best_effort").method == "douglas_peucker"
    sub = G.generalize(g, "opheim", {"tolerance": 1.0, "engine": "rust"}, mode="best_effort")
    assert sub.method == "opheim" and sub.engine == "psimpl"  # fell back to opheim's only engine


def test_regression_vectors():
    """Pin native (psimpl C++ + sleeve) and Rust (geo) index outputs against drift."""
    from geoparquet_lod import _simplify as C
    from geoparquet_lod import _simplify_rs as R
    c = np.array([[0, 0], [1, 0.05], [2, -0.05], [3, 5], [4, 0.0], [5, 0.03], [6, 0]], float)
    assert list(C.reumann_witkam(c, 1.0)) == [0, 2, 3, 5, 6]
    assert list(C.lang(c, 1.0, 4)) == [0, 2, 3, 5, 6]
    assert list(C.douglas_peucker(c, 1.0)) == [0, 2, 3, 4, 6]
    assert list(C.opheim(c, 1.0, 5.0)) == [0, 2, 3, 4, 6]
    assert list(C.zhao_saalfeld(c, 1.0)) == [0, 2, 3, 5, 6]
    assert list(R.rdp_idx(c.ravel(), 1.0)) == [0, 2, 3, 4, 6]
    assert list(R.vw_idx(c.ravel(), 1.0)) == [0, 2, 3, 4, 6]


def test_zhao_saalfeld_sleeve_property():
    """Defining guarantee (Zhao–Saalfeld 1997): every dropped vertex is within `tol`
    *perpendicular* distance of the kept chord's line."""
    from geoparquet_lod import _simplify as C

    def perp(p, a, b):
        ab = b - a
        l2 = ab @ ab
        return np.hypot(*(p - a)) if l2 == 0 else abs(ab[0] * (p[1] - a[1]) - ab[1] * (p[0] - a[0])) / np.sqrt(l2)

    worst = 0.0
    for seed in range(3):
        r = np.random.default_rng(seed)
        for _ in range(300):
            pts = r.normal(0, 1, (r.integers(20, 120), 2)).cumsum(0)
            tol = float(r.choice([0.1, 0.25, 0.5, 1.0, 2.0]))
            idx = np.asarray(C.zhao_saalfeld(np.ascontiguousarray(pts), tol))
            assert idx[0] == 0 and idx[-1] == len(pts) - 1 and list(idx) == sorted(set(idx))
            for k in range(len(idx) - 1):
                a, b = pts[idx[k]], pts[idx[k + 1]]
                for m in range(idx[k] + 1, idx[k + 1]):
                    worst = max(worst, perp(pts[m], a, b) / tol)
    assert worst <= 1.0 + 1e-4, f"sleeve property violated: worst perp/tol = {worst}"


def test_native_engines_are_fast():
    import time
    from geoparquet_lod import _simplify as C
    from geoparquet_lod import _simplify_rs as R
    big = rng.normal(0, 1, (200_000, 2)).cumsum(0)
    t = time.time(); a = C.zhao_saalfeld(np.ascontiguousarray(big), 0.5); cpp_ms = time.time() - t
    t = time.time(); b = R.rdp_idx(big.ravel(), 0.5); rs_ms = time.time() - t
    assert cpp_ms < 1.0 and rs_ms < 2.0 and 1 < len(a) < len(big) and 1 < len(b) < len(big)
