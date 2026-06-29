"""Pluggable spatial-indexing layer (§4.2, §7.4) — ordering curves, DGGS cell systems,
and index-kind builders, each a multi-engine registry like the simplification backends."""
import json

import numpy as np
import pytest
from shapely.geometry import Point

from geoparquet_lod import cells
from geoparquet_lod import ordering as O
from geoparquet_lod.index import builders as B, framing

rng = np.random.default_rng(7)


def _pts(n=400):
    lon, lat = rng.uniform(6, 10, n), rng.uniform(46, 48, n)
    return np.array([Point(x, y) for x, y in zip(lon, lat)], dtype=object), lon, lat


# ---------------------------------------------------------------- ordering curves
def test_ordering_curves_registered():
    curves = O.available_curves()
    for c in ("hilbert", "z", "morton", "geohash", "s2", "h3", "none"):
        assert c in curves
    assert O.curve_engines("hilbert")[0] == "numpy"  # default stays pure-numpy


@pytest.mark.parametrize("curve", ["hilbert", "z", "morton", "geohash", "s2", "h3", "none"])
def test_ordering_is_a_permutation(curve):
    geoms, _, _ = _pts()
    idx = O.order_indices(geoms, curve, "centroid")
    assert sorted(idx.tolist()) == list(range(len(geoms)))


def test_morton_is_alias_of_z():
    geoms, _, _ = _pts()
    assert np.array_equal(O.ordering_key(geoms, "morton", "centroid"),
                          O.ordering_key(geoms, "z", "centroid"))


def test_dggs_curves_cluster_neighbours():
    # two tight clusters far apart — a DGGS ordering must group each cluster contiguously
    a = [Point(6.0 + rng.normal(0, 1e-3), 46.0 + rng.normal(0, 1e-3)) for _ in range(50)]
    b = [Point(9.5 + rng.normal(0, 1e-3), 47.8 + rng.normal(0, 1e-3)) for _ in range(50)]
    geoms = np.array(a + b, dtype=object)
    for curve in ("s2", "h3", "geohash", "hilbert"):
        order = O.order_indices(geoms, curve, "centroid")
        labels = (order >= 50).astype(int)  # which original cluster each ordered row came from
        flips = int(np.sum(np.abs(np.diff(labels))))
        assert flips <= 2, f"{curve}: clusters not contiguous ({flips} flips)"


# ---------------------------------------------------------------- DGGS cell encoders
def test_cell_systems_registered():
    av = cells.available()
    assert "s2" in av and "h3" in av and "geohash" in av


@pytest.mark.parametrize("system", ["s2", "h3", "geohash"])
def test_cell_encode(system):
    _, lon, lat = _pts(200)
    ids, eng, desc = cells.encode(system, lon, lat)
    assert ids.dtype == np.uint64 and len(ids) == 200
    # deterministic
    ids2, _, _ = cells.encode(system, lon, lat)
    assert np.array_equal(ids, ids2)


@pytest.mark.parametrize("system,engines", [(s, cells.engines_for(s)) for s in ("s2", "h3", "geohash")])
def test_all_cell_engines_agree(system, engines):
    """Every engine for a system must produce the SAME canonical cell id (so engine choice is
    transparent) — the Rust crates (h3o/s2) are bit-identical to the Python references."""
    if len(engines) < 2:
        pytest.skip(f"{system}: only one engine ({engines})")
    _, lon, lat = _pts(200)
    res = {"s2": 13, "h3": 9, "geohash": None}[system]
    ref, _, _ = cells.encode(system, lon, lat, res, engine=engines[0])
    for e in engines[1:]:
        other, _, _ = cells.encode(system, lon, lat, res, engine=e)
        assert np.array_equal(ref, other), f"{system}: engine {e} disagrees with {engines[0]}"


@pytest.mark.parametrize("curve", ["hilbert", "z"])
def test_all_ordering_engines_permute(curve):
    geoms, _, _ = _pts(200)
    for e in O.curve_engines(curve):
        idx = O.order_indices(geoms, curve, "centroid", engine=e)
        assert sorted(idx.tolist()) == list(range(len(geoms)))


def test_cell_resolution_changes_ids_for_s2_h3():
    _, lon, lat = _pts(100)
    for system, coarse, fine in [("s2", 8, 20), ("h3", 4, 11)]:
        c, _, _ = cells.encode(system, lon, lat, coarse)
        f, _, _ = cells.encode(system, lon, lat, fine)
        assert len(set(c.tolist())) <= len(set(f.tolist()))  # coarser => fewer distinct cells


# ---------------------------------------------------------------- index builders
def _boxes(n=600):
    b = np.empty((n, 4))
    b[:, 0] = rng.uniform(0, 100, n); b[:, 1] = rng.uniform(0, 100, n)
    b[:, 2] = b[:, 0] + rng.uniform(0, 3, n); b[:, 3] = b[:, 1] + rng.uniform(0, 3, n)
    scales = np.column_stack([np.ones(n), rng.choice([1e3, 1e5, 1e12], n)])
    return b, scales


def test_index_kinds_registered():
    av = B.available()
    for k in ("rtree_scale", "hilbert_rtree", "kdtree", "grid"):
        assert av.get(k), k
    for reserved in ("quadtree", "hilbert_range"):
        assert av.get(reserved) == []  # reserved kind code, no builder
        assert not B.has_builder(reserved)


@pytest.mark.parametrize("kind", ["hilbert_rtree", "kdtree", "grid"])
def test_index_query_matches_brute_force(kind):
    b, scales = _boxes()
    cx, cy = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2
    blob, params, entries, eng = B.build(kind, b, scales, {})
    name, payload = framing.parse_blob(blob)
    assert name == kind and entries == len(b) and "engine" in params
    for _ in range(40):
        qx, qy = rng.uniform(0, 90), rng.uniform(0, 90)
        box = (qx, qy, qx + rng.uniform(2, 15), qy + rng.uniform(2, 15))
        got = set(B.query(kind, payload, box))
        if kind == "kdtree":  # indexes centroids
            truth = set(np.where((cx >= box[0]) & (cx <= box[2]) & (cy >= box[1]) & (cy <= box[3]))[0].tolist())
            assert got == truth
        elif kind == "grid":  # conservative superset of true box overlaps
            truth = set(np.where(~((b[:, 2] < box[0]) | (b[:, 0] > box[2]) | (b[:, 3] < box[1]) | (b[:, 1] > box[3])))[0].tolist())
            assert truth.issubset(got)
        else:  # hilbert_rtree: exact box overlap
            truth = set(np.where(~((b[:, 2] < box[0]) | (b[:, 0] > box[2]) | (b[:, 3] < box[1]) | (b[:, 1] > box[3])))[0].tolist())
            assert got == truth


def test_reserved_index_kind_has_no_builder():
    b, scales = _boxes(50)
    with pytest.raises(KeyError):
        B.build("quadtree", b, scales, {})


# ---------------------------------------------------------------- writer end-to-end
def test_m4_tile_pyramid(tmp_path):
    """M4 — {z}/{x}/{y} → row-group directory matches brute-force bbox+scale pruning."""
    import geopandas as gpd
    import pyarrow.parquet as pq
    from shapely.geometry import Point
    from geoparquet_lod import write, validate_file, GPLODReader
    from geoparquet_lod.index import tile_pyramid as TP
    from geoparquet_lod.mapping import scale_at_zoom

    r = np.random.default_rng(0)
    gdf = gpd.GeoDataFrame({"v": range(2000)},
                           geometry=[Point(r.uniform(6, 10), r.uniform(46, 48)) for _ in range(2000)],
                           crs="EPSG:4326")
    cfg = {"output": {"tile_pyramid": True, "row_group_rows": 200},
           "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
           "indexes": [{"kind": "rtree_scale"}], "mode": "strict"}
    out = str(tmp_path / "m4.geoparquet")
    write(gdf, cfg, out, validate=False)
    td = json.loads(pq.ParquetFile(out).schema_arrow.metadata[b"geo_lod"])["tiles"]
    assert td["scheme"] == "xyz" and td["entries"] > 0

    rd = GPLODReader(out)
    t = pq.read_table(out)
    bx = t.column("bbox").combine_chunks()
    bnd = np.column_stack([bx.field(f).to_numpy(zero_copy_only=False) for f in ("xmin", "ymin", "xmax", "ymax")])
    vmin = t.column("vis_min_scale").to_numpy(); vmax = t.column("vis_max_scale").to_numpy()
    ng = pq.ParquetFile(out).num_row_groups
    sz = 200
    prg = np.array([(bnd[i * sz:(i + 1) * sz, 0].min(), bnd[i * sz:(i + 1) * sz, 1].min(),
                     bnd[i * sz:(i + 1) * sz, 2].max(), bnd[i * sz:(i + 1) * sz, 3].max(),
                     vmin[i * sz:(i + 1) * sz].min(), vmax[i * sz:(i + 1) * sz].max()) for i in range(ng)])
    mism = 0
    for z in range(td["minzoom"], td["maxzoom"] + 1):
        s = scale_at_zoom(z)
        for tx in range(TP._tile_x(6, z), TP._tile_x(10, z) + 1):
            for ty in range(TP._tile_y(48, z), TP._tile_y(46, z) + 1):
                tw, ts, te, tn = TP.tile_bounds(z, tx, ty)
                truth = {i for i in range(ng) if prg[i, 4] <= s < prg[i, 5]
                         and not (prg[i, 2] < tw or prg[i, 0] > te or prg[i, 3] < ts or prg[i, 1] > tn)}
                if set(rd.tile_row_groups(z, tx, ty)) != truth:
                    mism += 1
    assert mism == 0
    assert validate_file(out)["ok"] and gpd.read_parquet(out).shape[0] == 2000


def test_writer_with_all_capabilities(tmp_path):
    import geopandas as gpd
    import pyarrow.parquet as pq
    from geoparquet_lod import write, validate_file

    geoms, _, _ = _pts(300)
    gdf = gpd.GeoDataFrame({"v": range(300)}, geometry=list(geoms), crs="EPSG:4326")
    cfg = {
        "ordering": {"curve": "h3", "resolution": 9},
        "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
        "cell_columns": [
            {"column": "s2_13", "system": "s2", "resolution": 13},
            {"column": "h3_8", "system": "h3", "resolution": 8},
            {"column": "gh", "system": "geohash"},
        ],
        "indexes": [{"kind": "rtree_scale"}, {"kind": "hilbert_rtree"}, {"kind": "kdtree"}, {"kind": "grid", "params": {"nx": 32, "ny": 32}}],
        "mode": "strict",
    }
    out = str(tmp_path / "all.geoparquet")
    write(gdf, cfg, out, validate=False)

    pf = pq.ParquetFile(out)
    gl = json.loads(pf.schema_arrow.metadata[b"geo_lod"])
    assert {"s2_13", "h3_8", "gh"} <= set(pf.schema_arrow.names)
    assert gl["ordering"]["curve"] == "h3" and gl["ordering"]["resolution"] == 9
    assert {d["system"] for d in gl["dggs"]} == {"s2", "h3", "geohash"}
    assert [i["kind"] for i in gl["indexes"]] == ["rtree_scale", "hilbert_rtree", "kdtree", "grid"]
    assert all(i["params"].get("engine") for i in gl["indexes"])
    assert validate_file(out)["ok"]
