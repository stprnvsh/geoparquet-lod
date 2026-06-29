import numpy as np
import pyarrow.parquet as pq
import pytest
import shapely

from geoparquet_lod import GPLODReader, validate_file, write
from geoparquet_lod.selection import NonContiguousVisibilityError


def test_superset_vanilla_read(built_file, roads_gdf):
    """An unaware GeoParquet reader sees the full-resolution dataset (§3)."""
    gpd = pytest.importorskip("geopandas")
    path, res = built_file
    gdf = gpd.read_parquet(path)
    assert len(gdf) == len(roads_gdf) == res.n_rows
    assert gdf.geometry.notna().all()
    # full-resolution primary: same total vertex count as the input
    in_verts = int(shapely.get_num_coordinates(np.asarray(roads_gdf.geometry.values)).sum())
    out_verts = int(shapely.get_num_coordinates(np.asarray(gdf.geometry.values)).sum())
    assert in_verts == out_verts


def test_geo_lod_metadata_present(built_file):
    path, _ = built_file
    glod = GPLODReader(path).geo_lod
    assert glod["version"] == "0.1.1"
    assert glod["canonical_crs"]["code"] == 4326
    assert len(glod["selection_levels"]) == 3
    assert len(glod["geometric_levels"]) == 2
    assert glod["indexes"][0]["kind"] == "rtree_scale"
    # receipt
    proc = glod["processing"]
    assert proc["source"]["fingerprint"]["algorithm"] == "sha256"
    assert proc["substitutions"] == []
    assert proc["ordering_applied"]["curve"] == "hilbert"


def test_multiple_row_groups(built_file):
    path, res = built_file
    md = pq.read_metadata(path)
    assert md.num_row_groups > 1  # 1500 rows / 400 => 4 groups
    assert res.geo_lod["processing"]["ordering_applied"]["row_groups_written"] == md.num_row_groups


def test_visibility_stamping_monotonic(built_file):
    path, _ = built_file
    t = pq.read_table(path)
    typ = t.column("type").to_numpy(zero_copy_only=False)
    vmin = t.column("vis_min_scale").to_numpy(zero_copy_only=False)
    vmax = t.column("vis_max_scale").to_numpy(zero_copy_only=False)
    # motorways visible from far out: vis_max is the coarse sentinel
    mot = typ == "highway.motorway"
    assert np.all(vmax[mot] == 1e12)
    # service roads: not motorway/primary (band A), but all rows have element in
    # (edge,node) so they match band B [10000,100000) and band C [1,10000) =>
    # contiguous run, vis_min=1, vis_max=100000 (band B's coarse edge).
    svc = typ == "service"
    assert np.all(vmin[svc] == 1)
    assert np.all(vmax[svc] == 100000)


def test_reader_index_parity(built_file):
    """rtree_scale descent returns exactly the brute-force row set (§7.4.1, §7.6)."""
    path, _ = built_file
    r = GPLODReader(path)
    viewport = (8.55, 47.47, 8.70, 47.55)
    for scale in (1.0, 5000.0, 50000.0, 5e11):
        idx = sorted(r.select_rows(viewport, scale, use_index=True).tolist())
        noidx = sorted(r.select_rows(viewport, scale, use_index=False).tolist())
        assert idx == noidx


def test_reader_query_picks_geometric_level(built_file):
    path, _ = built_file
    r = GPLODReader(path)
    assert r.geom_column_for_scale(500000) == "geometry_s40"
    assert r.geom_column_for_scale(50000) == "geometry_s10"
    assert r.geom_column_for_scale(5000) == "geometry"   # falls back to primary
    gdf = r.query((8.5, 47.45, 8.8, 47.6), 500000.0)
    assert "type" in gdf.columns and len(gdf) > 0


def test_geometric_levels_reduce_vertices(built_file):
    path, _ = built_file
    t = pq.read_table(path)
    prim = shapely.from_wkb(t.column("geometry").to_numpy(zero_copy_only=False))
    s40 = shapely.from_wkb(t.column("geometry_s40").to_numpy(zero_copy_only=False))
    assert shapely.get_num_coordinates(s40).sum() < shapely.get_num_coordinates(prim).sum()


def test_validation_passes(built_file):
    path, _ = built_file
    report = validate_file(path)
    assert report["ok"], report["failures"]
    assert all(report["checks"].values())


def test_strict_rejects_noncontiguous(roads_gdf, tmp_path):
    """A row matching bands 0 and 2 but not 1 must fail in strict mode (§6.3)."""
    cfg = {
        "output": {"canonical_crs": "EPSG:4326", "simplification_crs": "EPSG:2056"},
        "selection_bands": [
            {"range": {"min_scale": 100000, "max_scale": 1e12}, "authored_in": "sql",
             "sql": "type = 'highway.motorway'"},
            {"range": {"min_scale": 10000, "max_scale": 100000}, "authored_in": "sql",
             "sql": "type = 'highway.primary'"},
            {"range": {"min_scale": 1, "max_scale": 10000}, "authored_in": "sql",
             "sql": "type = 'highway.motorway'"},
        ],
        "mode": "strict",
    }
    with pytest.raises(NonContiguousVisibilityError):
        write(roads_gdf, cfg, str(tmp_path / "bad.parquet"), validate=False)


def test_best_effort_records_over_inclusion(roads_gdf, tmp_path):
    cfg = {
        "output": {"canonical_crs": "EPSG:4326", "simplification_crs": "EPSG:2056"},
        "selection_bands": [
            {"range": {"min_scale": 100000, "max_scale": 1e12}, "authored_in": "sql",
             "sql": "type = 'highway.motorway'"},
            {"range": {"min_scale": 10000, "max_scale": 100000}, "authored_in": "sql",
             "sql": "type = 'highway.primary'"},
            {"range": {"min_scale": 1, "max_scale": 10000}, "authored_in": "sql",
             "sql": "type = 'highway.motorway'"},
        ],
        "mode": "best_effort",
    }
    res = write(roads_gdf, cfg, str(tmp_path / "be.parquet"), validate=True)
    subs = res.receipt["substitutions"]
    assert any("over_included_rows" in s for s in subs)


def test_empty_selection_uses_finite_sentinel(roads_gdf, tmp_path):
    """Empty selection_levels => all visible; vis_max is the finite sentinel, not inf (§4.7)."""
    cfg = {"output": {"canonical_crs": "EPSG:4326"}, "selection_bands": [], "mode": "strict"}
    out = str(tmp_path / "empty.parquet")
    write(roads_gdf, cfg, out, validate=True)
    t = pq.read_table(out)
    vmax = t.column("vis_max_scale").to_numpy(zero_copy_only=False)
    assert np.all(np.isfinite(vmax)) and np.allclose(vmax, 1e12)
    assert validate_file(out)["ok"]


def test_columns_tier_band(roads_gdf, tmp_path):
    """A band authored as a precomputed boolean column validates correctly (§6.2)."""
    gdf = roads_gdf.copy()
    gdf["is_major"] = gdf["type"].isin(["highway.motorway", "highway.primary"])
    cfg = {
        "output": {"canonical_crs": "EPSG:4326"},
        "selection_bands": [
            {"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "columns",
             "columns": "is_major"},
        ],
        "mode": "strict",
    }
    out = str(tmp_path / "cols.parquet")
    write(gdf, cfg, out, validate=True)   # would have wrongly failed before the fix
    t = pq.read_table(out)
    major = t.column("is_major").to_numpy(zero_copy_only=False)
    vmax = t.column("vis_max_scale").to_numpy(zero_copy_only=False)
    assert np.all(vmax[major] == 1e12)
    assert np.all(vmax[~major] == 0)
    assert validate_file(out)["ok"]


def test_missing_index_builder_fails_loud(roads_gdf, tmp_path):
    cfg = {
        "output": {"canonical_crs": "EPSG:4326"},
        "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12},
                             "authored_in": "sql", "sql": "TRUE"}],
        # quadtree is a reserved kind code (§7.4) with no builder yet — must fail loud.
        "indexes": [{"kind": "quadtree"}],
        "mode": "strict",
    }
    with pytest.raises(RuntimeError, match="no builder for index kind"):
        write(roads_gdf, cfg, str(tmp_path / "x.parquet"), validate=False)
