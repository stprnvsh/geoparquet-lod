import numpy as np
import pytest
import shapely


def _random_line(rng, x0, y0):
    k = int(rng.integers(6, 14))
    xs = x0 + np.cumsum(rng.normal(0, 0.0015, k))
    ys = y0 + np.cumsum(rng.normal(0, 0.0015, k))
    return shapely.LineString(np.column_stack([xs, ys]))


@pytest.fixture
def roads_gdf():
    """Synthetic SUMO-like road network: multi-vertex LineStrings, EPSG:4326."""
    gpd = pytest.importorskip("geopandas")
    rng = np.random.default_rng(42)
    n = 1500
    x0 = rng.uniform(8.50, 8.80, n)
    y0 = rng.uniform(47.45, 47.60, n)
    geom = [_random_line(rng, x0[i], y0[i]) for i in range(n)]
    typ = rng.choice(
        ["highway.motorway", "highway.primary", "residential", "service"],
        n, p=[0.05, 0.15, 0.45, 0.35],
    )
    element = rng.choice(["edge", "node"], n, p=[0.7, 0.3])
    return gpd.GeoDataFrame({"type": typ, "element": element}, geometry=geom, crs="EPSG:4326")


@pytest.fixture
def config_dict():
    return {
        "output": {
            "primary_column": "geometry", "canonical_crs": "EPSG:4326",
            "simplification_crs": "EPSG:2056", "row_group_rows": 400, "bbox_column": "bbox",
        },
        "ordering": {"curve": "hilbert", "sort_point": "centroid"},
        "selection_bands": [
            {"range": {"min_scale": 100000, "max_scale": 1e12}, "authored_in": "sql",
             "sql": "type IN ('highway.motorway','highway.primary')"},
            {"range": {"min_scale": 10000, "max_scale": 100000}, "authored_in": "ast",
             "ast": {"op": "in", "column": "element", "values": ["edge", "node"]}},
            {"range": {"min_scale": 1, "max_scale": 10000}, "authored_in": "sql", "sql": "TRUE"},
        ],
        "geometric_levels": [
            {"column": "geometry_s40", "range": {"min_scale": 100000, "max_scale": 1e12},
             "method": "douglas_peucker", "method_params": {"tolerance": 40.0}},
            {"column": "geometry_s10", "range": {"min_scale": 10000, "max_scale": 100000},
             "method": "visvalingam", "method_params": {"tolerance": 10.0}},
        ],
        "indexes": [{"kind": "rtree_scale", "params": {"node_size": 8}}],
        "mode": "strict",
    }


@pytest.fixture
def built_file(roads_gdf, config_dict, tmp_path):
    from geoparquet_lod import write
    out = str(tmp_path / "roads.gplod.parquet")
    res = write(roads_gdf, config_dict, out)
    return out, res
