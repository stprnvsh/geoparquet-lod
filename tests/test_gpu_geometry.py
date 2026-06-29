"""M2 — GPU-ready struct-of-arrays (GeoArrow separated) geometry columns."""
import json

import geopandas as gpd
import numpy as np
import pyarrow.parquet as pq
import pytest
import shapely
from shapely.geometry import LineString, Point, Polygon, MultiPolygon

from geoparquet_lod import soa, write, validate_file


@pytest.mark.parametrize("geoms", [
    [Point(i, i + 1) for i in range(40)],
    [LineString([(0, 0), (1, 1), (2, 0)]) for _ in range(40)],
    [Polygon([(0, 0), (2, 0), (2, 2), (0, 2), (0, 0)], [[(0.5, 0.5), (1, 0.5), (0.7, 1), (0.5, 0.5)]]) for _ in range(20)],
    [MultiPolygon([Polygon([(0, 0), (1, 0), (1, 1), (0, 0)]), Polygon([(2, 2), (3, 2), (3, 3), (2, 2)])]) for _ in range(20)],
])
def test_soa_roundtrip(geoms):
    g = np.array(geoms, dtype=object)
    arr, desc = soa.geoms_to_soa(g)
    back = soa.soa_to_geoms(arr.combine_chunks() if hasattr(arr, "combine_chunks") else arr,
                            desc["geometry_type"], desc["dims"])
    assert all(a.equals(b) for a, b in zip(g.tolist(), back.tolist()))
    assert desc["encoding"] == "geoarrow_separated_soa"


def test_writer_emits_soa_columns(tmp_path):
    rng = np.random.default_rng(0)
    geoms = [LineString([(rng.uniform(6, 10), rng.uniform(46, 48)) for _ in range(rng.integers(2, 6))])
             for _ in range(200)]
    gdf = gpd.GeoDataFrame({"cls": ["a"] * 200}, geometry=geoms, crs="EPSG:4326")
    cfg = {
        "output": {"gpu_soa": True},
        "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
        "geometric_levels": [{"column": "geometry_z10", "range": {"min_scale": 1e5, "max_scale": 1e12},
                              "method": "douglas_peucker", "method_params": {"tolerance": 0.005}}],
        "indexes": [{"kind": "rtree_scale"}], "mode": "strict",
    }
    out = str(tmp_path / "m2.geoparquet")
    write(gdf, cfg, out, validate=False)

    pf = pq.ParquetFile(out)
    gl = json.loads(pf.schema_arrow.metadata[b"geo_lod"])
    assert {"geometry__soa", "geometry_z10__soa"} <= set(pf.schema_arrow.names)
    soa_meta = {d["source_column"]: d for d in gl["gpu"]["soa"]}
    assert set(soa_meta) == {"geometry", "geometry_z10"}

    # the SoA column reconstructs the EXACT same geometry as the WKB primary
    t = pq.read_table(out)
    wkb_geoms = shapely.from_wkb(t.column("geometry").to_numpy(zero_copy_only=False))
    d = soa_meta["geometry"]
    soa_geoms = soa.soa_to_geoms(t.column("geometry__soa").combine_chunks(), d["geometry_type"], d["dims"])
    assert all(a.equals(b) for a, b in zip(wkb_geoms.tolist(), soa_geoms.tolist()))

    # unaware GeoParquet reader still opens it as the normal full-res dataset
    g = gpd.read_parquet(out)
    assert len(g) == 200 and g.geometry.iloc[0].geom_type == "LineString"
    assert validate_file(out)["ok"]


def _extract(out, kind):
    fb = open(out, "rb").read()
    gl = json.loads(pq.ParquetFile(out).schema_arrow.metadata[b"geo_lod"])
    d = {b["kind"]: b for b in gl["gpu"]["blobs"]}[kind]
    from geoparquet_lod.index import framing
    _, payload = framing.parse_blob(framing.extract_blob(fb, d["footer_offset"], d["length"]))
    return payload, d


def test_m5_gpu_geometry_blob(tmp_path):
    """M5 — quantized int32 geometry blob; dequant agrees with the WKB primary within the grid."""
    from geoparquet_lod import gpu_geometry
    rng = np.random.default_rng(0)
    geoms = [LineString([(rng.uniform(6, 10), rng.uniform(46, 48)) for _ in range(4)]) for _ in range(150)]
    gdf = gpd.GeoDataFrame({"v": range(150)}, geometry=geoms, crs="EPSG:4326")
    cfg = {"output": {"gpu_quantize": True},
           "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
           "indexes": [{"kind": "rtree_scale"}], "mode": "strict"}
    out = str(tmp_path / "m5.geoparquet")
    write(gdf, cfg, out, validate=False)
    payload, d = _extract(out, "gpu_geometry")
    back = gpu_geometry.decode(payload)
    wkb = shapely.from_wkb(pq.read_table(out).column("geometry").to_numpy(zero_copy_only=False))
    err = max(a.hausdorff_distance(b) for a, b in zip(wkb.tolist(), back.tolist()))
    assert err <= 1.5 * max(d["grid"]["scale"])      # agreement invariant
    assert len(open(out, "rb").read()) and gpd.read_parquet(out).shape[0] == 150   # unaware-safe
    assert validate_file(out)["ok"]


def test_m7_tess_mesh_blob(tmp_path):
    """M7 — pre-tessellated meshes; tessellated area == polygon area, indices in range."""
    from geoparquet_lod import tess_mesh
    rng = np.random.default_rng(0)
    polys = [Polygon([(x, y), (x + 0.01, y), (x + 0.01, y + 0.01), (x, y + 0.01)])
             for x, y in zip(rng.uniform(6, 10, 120), rng.uniform(46, 48, 120))]
    gdf = gpd.GeoDataFrame({"v": range(120)}, geometry=polys, crs="EPSG:4326")
    cfg = {"output": {"gpu_tessellate": True},
           "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
           "indexes": [{"kind": "rtree_scale"}], "mode": "strict"}
    out = str(tmp_path / "m7.geoparquet")
    write(gdf, cfg, out, validate=False)
    payload, d = _extract(out, "tess_mesh")
    meshes = tess_mesh.decode(payload)
    wkb = shapely.from_wkb(pq.read_table(out).column("geometry").to_numpy(zero_copy_only=False))

    def area(v, t):
        return sum(abs((v[t[i + 1]][0] - v[t[i]][0]) * (v[t[i + 2]][1] - v[t[i]][1])
                       - (v[t[i + 2]][0] - v[t[i]][0]) * (v[t[i + 1]][1] - v[t[i]][1])) / 2
                   for i in range(0, len(t), 3))
    for (v, t), poly in zip(meshes, wkb.tolist()):
        assert len(t) % 3 == 0 and (len(t) == 0 or t.max() < len(v))   # valid local indices
        assert abs(area(v, t) - poly.area) < 1e-12                      # area conserved
    assert validate_file(out)["ok"]


def test_m7_tess_mesh_requires_polygons():
    from geoparquet_lod import tess_mesh
    with pytest.raises(tess_mesh.NotPolygonal):
        tess_mesh.build(np.array([LineString([(0, 0), (1, 1)])], dtype=object))


def test_soa_off_by_default(tmp_path):
    gdf = gpd.GeoDataFrame({"v": [1, 2]}, geometry=[Point(0, 0), Point(1, 1)], crs="EPSG:4326")
    cfg = {"selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
           "mode": "strict"}
    out = str(tmp_path / "nosoa.geoparquet")
    write(gdf, cfg, out, validate=False)
    names = pq.ParquetFile(out).schema_arrow.names
    assert not any(n.endswith("__soa") for n in names)
