"""M0 — mapping-spec layer: scale↔zoom binding, dataset descriptor, conformance classes."""
import json

import geopandas as gpd
import numpy as np
import pyarrow.parquet as pq
import pytest
from shapely.geometry import LineString

from geoparquet_lod import mapping as M
from geoparquet_lod import write, validate_file, GPLODReader


def test_scale_zoom_binding_roundtrip():
    for z in (0, 3, 6.5, 10, 14, 22):
        assert abs(M.zoom_at_scale(M.scale_at_zoom(z)) - z) < 1e-9
    assert M.scale_at_zoom(0) == M.WMTS_SCALE_Z0
    # halving per zoom (WMTS GoogleMapsCompatible)
    assert abs(M.scale_at_zoom(1) - M.WMTS_SCALE_Z0 / 2) < 1e-6


def test_build_descriptor_from_geo_lod():
    geo_lod = {
        "primary_column": "geometry", "canonical_crs": {"authority": "EPSG", "code": 4326},
        "geometric_levels": [
            {"column": "geometry_z6", "applicable_range": {"min_scale": 8.7e6, "max_scale": 1e12}},
            {"column": "geometry_z10", "applicable_range": {"min_scale": 5.4e5, "max_scale": 8.7e6}},
        ],
        "selection_levels": [{"applicable_range": {"min_scale": 1, "max_scale": 1e12},
                              "visibility_columns": {"min": "vis_min_scale", "max": "vis_max_scale"}}],
        "dggs": [{"column": "h3_8"}],
    }
    d = M.build_descriptor(geo_lod, [6.0, 45.8, 10.5, 47.8],
                           info={"name": "CH roads", "attribution": "© Overture", "geometry_type": "LineString",
                                 "fields": {"road_class": "string"}})
    assert d["bounds"] == [6.0, 45.8, 10.5, 47.8]
    assert d["scale_range"]["min_scale"] == 1 and d["scale_range"]["max_scale"] == 1e12
    assert d["scale_binding"]["convention"] == "wmts_google_maps_compatible"
    # zoom_range derived from the scale range via the binding
    assert d["zoom_range"]["minzoom"] == 0 and d["zoom_range"]["maxzoom"] >= 29
    lyr = d["layers"][0]
    assert lyr["geometry_type"] == "LineString"
    assert lyr["geometric_level_columns"] == ["geometry_z6", "geometry_z10"]
    assert lyr["cell_columns"] == ["h3_8"] and lyr["fields"] == {"road_class": "string"}
    assert M.descriptor_is_valid(d)


def test_conformance_levels():
    base = {"primary_column": "geometry", "geometric_levels": [], "selection_levels": []}
    assert M.conformance_class(base) == "core"
    assert M.conformance_class({**base, "indexes": [{"kind": "rtree_scale"}]}) == "extended"
    assert M.conformance_class({**base, "selection_levels": [{"predicate_sql": "TRUE"}]}) == "extended"
    mapping = {**base, "descriptor": M.build_descriptor(base, [0, 0, 1, 1])}
    assert M.conformance_class(mapping) == "mapping"


def test_m1_fast_parquet_encodings(tmp_path):
    """M1 — hot Tier-1 columns get fast native encodings an unaware reader still decodes."""
    from shapely.geometry import Point
    rng = np.random.default_rng(0)
    gdf = gpd.GeoDataFrame({"cls": ["a"] * 300},
                           geometry=[Point(rng.uniform(6, 10), rng.uniform(46, 48)) for _ in range(300)],
                           crs="EPSG:4326")
    cfg = {"selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
           "cell_columns": [{"column": "h3_8", "system": "h3", "resolution": 8}],
           "indexes": [{"kind": "rtree_scale"}], "mode": "strict"}
    out = str(tmp_path / "m1.geoparquet")
    write(gdf, cfg, out, validate=False)
    pf = pq.ParquetFile(out)
    rg = pf.metadata.row_group(0)
    enc = {rg.column(i).path_in_schema: set(rg.column(i).encodings) for i in range(rg.num_columns)}
    assert "DELTA_BINARY_PACKED" in enc["h3_8"]      # uint64 cell ids
    # visibility floats stay dictionary-encoded — compresses hard AND the WASM reader can decode it
    assert "RLE_DICTIONARY" in enc["vis_min_scale"] and "RLE_DICTIONARY" in enc["vis_max_scale"]
    assert "BYTE_STREAM_SPLIT" not in enc["vis_min_scale"]
    assert "RLE_DICTIONARY" in enc["cls"]            # strings still dictionary-encoded
    assert validate_file(out)["ok"]                  # unaware-decodable + still valid


def test_writer_emits_descriptor_and_mapping_conformance(tmp_path):
    rng = np.random.default_rng(0)
    geoms = [LineString([(rng.uniform(6, 10), rng.uniform(46, 48)) for _ in range(4)]) for _ in range(200)]
    gdf = gpd.GeoDataFrame({"road_class": ["primary"] * 200}, geometry=geoms, crs="EPSG:4326")
    cfg = {
        "ordering": {"curve": "hilbert"},
        "descriptor": {"name": "Test roads", "attribution": "© test", "style": {"url": "https://x/style.json"}},
        "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
        "geometric_levels": [{"column": "geometry_z10", "range": {"min_scale": 1e5, "max_scale": 1e12},
                              "method": "douglas_peucker", "method_params": {"tolerance": 0.01}}],
        "indexes": [{"kind": "rtree_scale"}],
        "mode": "strict",
    }
    out = str(tmp_path / "m0.geoparquet")
    write(gdf, cfg, out, validate=False)

    gl = json.loads(pq.ParquetFile(out).schema_arrow.metadata[b"geo_lod"])
    d = gl["descriptor"]
    assert d["name"] == "Test roads" and d["attribution"] == "© test"
    assert d["style"] == {"url": "https://x/style.json"}
    assert len(d["bounds"]) == 4 and d["bounds"][0] >= 5.9 and d["bounds"][2] <= 10.1
    assert d["layers"][0]["geometry_type"] == "LineString"
    assert "road_class" in d["layers"][0]["fields"]
    assert gl["conformance"] == "mapping"

    rep = validate_file(out)
    assert rep["ok"] and rep["conformance"] == "mapping" and rep["checks"]["descriptor_valid"]

    rd = GPLODReader(out)
    assert rd.conformance() == "mapping"
    assert rd.descriptor()["name"] == "Test roads"
    # scale↔zoom binding on the reader: a z11 view picks the right LOD column
    assert rd.geom_column_for_zoom(11) in ("geometry_z10", "geometry")
