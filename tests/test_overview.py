"""Coarse overview LOD level — `geoparquet_lod.soa.add_overview_level`.

A continental zoom-out should fetch + decode geometry for only the most important classes.  The
overview column bakes that into the bytes: simplified geometry for `keep_classes`, an empty line
for everything else.  These tests assert the band partition, the SoA/WKB round-trip (including the
empty rows), and that the streamed re-write preserves the footer-external rtree index verbatim.
"""
import hashlib
import json

import geopandas as gpd
import numpy as np
import pyarrow.parquet as pq
import shapely
from shapely.geometry import LineString

from geoparquet_lod import write
from geoparquet_lod.soa import SOA_SUFFIX, add_overview_level, soa_to_geoms
from geoparquet_lod.soa import _index_blob_specs  # noqa: PLC2701 — internal, exercised on purpose

S5 = 559082264.0287178 / 2 ** 5


def _build(tmp_path):
    """A small GP-LOD file with two geometric levels, an rtree index, and a class column."""
    rng = np.random.default_rng(0)
    classes, geoms = [], []
    for i in range(400):
        classes.append("motorway" if i % 5 == 0 else "trunk" if i % 7 == 0 else "residential")
        x0, y0 = rng.uniform(6, 10), rng.uniform(46, 48)
        geoms.append(LineString([(x0 + 0.002 * k, y0 + 0.0013 * k * (1 if k % 2 else -1)) for k in range(8)]))
    gdf = gpd.GeoDataFrame({"road_class": classes}, geometry=geoms, crs="EPSG:4326")
    cfg = {
        "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
        "geometric_levels": [
            {"column": "geometry_z6", "range": {"min_scale": 8.7e6, "max_scale": 1e12},
             "method": "douglas_peucker", "method_params": {"tolerance": 0.02}},
            {"column": "geometry_z10", "range": {"min_scale": 5.4e5, "max_scale": 8.7e6},
             "method": "douglas_peucker", "method_params": {"tolerance": 0.002}},
        ],
        "indexes": [{"kind": "rtree_scale"}],
        "mode": "strict",
    }
    out = str(tmp_path / "ov.geoparquet")
    write(gdf, cfg, out, validate=False)
    return out


def _index_sha(path):
    specs = _index_blob_specs(path, json.loads(pq.ParquetFile(path).schema_arrow.metadata[b"geo_lod"]))
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for start, length in specs:
            fh.seek(start)
            h.update(fh.read(length))
    return h.hexdigest(), specs


def test_overview_bands_roundtrip_and_index_preserved(tmp_path):
    out = _build(tmp_path)
    before_sha, before_specs = _index_sha(out)
    assert before_specs, "fixture should have a footer-external rtree blob"

    res = add_overview_level(out, class_column="road_class", keep_classes=("motorway", "trunk"),
                             source_column="geometry_z6", tolerance=0.03, min_zoom=5)

    pf = pq.ParquetFile(out)
    gl = json.loads(pf.schema_arrow.metadata[b"geo_lod"])
    lv = gl["geometric_levels"]

    # 1. overview is the first level over [S5, 1e12]; the old top band is capped to S5 — a clean
    #    half-open partition with no gap/overlap at the boundary.
    assert lv[0]["column"] == "geometry_z4"
    assert lv[0]["applicable_range"]["max_scale"] == 1e12
    assert abs(lv[0]["applicable_range"]["min_scale"] - S5) < 1
    assert lv[1]["column"] == "geometry_z6"
    assert abs(lv[1]["applicable_range"]["max_scale"] - S5) < 1
    assert lv[1]["applicable_range"]["min_scale"] < S5  # still covers the band below

    # 2. SoA descriptor registered for the overview column
    soa = next(d for d in gl["gpu"]["soa"] if d["source_column"] == "geometry_z4")
    assert soa["column"] == "geometry_z4" + SOA_SUFFIX and soa["geometry_type"] == 1

    # 3. round-trip: WKB reparses (incl. empties), SoA == WKB for majors, minors are empty
    t = pf.read(columns=["geometry_z4", "geometry_z4" + SOA_SUFFIX, "road_class"])
    wkb = shapely.from_wkb(t.column("geometry_z4").to_numpy(zero_copy_only=False))
    rec = soa_to_geoms(t.column("geometry_z4" + SOA_SUFFIX).combine_chunks(), soa["geometry_type"], soa["dims"])
    rc = np.array(t.column("road_class").to_pylist(), dtype=object)
    maj = np.isin(rc, ["motorway", "trunk"])
    assert len(wkb) == pf.metadata.num_rows
    assert res["kept"] == int(maj.sum()) == int(sum(not g.is_empty for g in wkb))
    assert all(a.equals_exact(b, 1e-9) for a, b in zip(wkb[maj], rec[maj]))
    assert all(g.is_empty for g in wkb[~maj])

    # 4. the footer-external rtree blob is copied verbatim (row order preserved → still valid).
    #    Its absolute offset legitimately shifts (the data section grew by two columns); what must
    #    hold is identical bytes/length and that it still sits immediately before the new footer.
    after_sha, after_specs = _index_sha(out)
    assert after_sha == before_sha
    assert [length for _, length in after_specs] == [length for _, length in before_specs]
    d = next(x for x in gl["indexes"] if x.get("kind") == "rtree_scale")
    assert d["footer_offset"] == d["length"]  # blob adjacent to footer


def test_overview_picks_at_continental_scale(tmp_path):
    out = _build(tmp_path)
    add_overview_level(out, class_column="road_class", source_column="geometry_z6", min_zoom=5)
    gl = json.loads(pq.ParquetFile(out).schema_arrow.metadata[b"geo_lod"])

    def column_for(scale):  # mirrors the reader's first-match geomColumnForScale
        for g in gl["geometric_levels"]:
            r = g["applicable_range"]
            if r["min_scale"] <= scale < r["max_scale"]:
                return g["column"]
        return gl["primary_column"]

    sc = lambda z: 559082264.0287178 / 2 ** z
    assert column_for(sc(4.2)) == "geometry_z4"   # continental → overview
    assert column_for(sc(5.5)) == "geometry_z6"   # country → full top band
    assert column_for(sc(8)) == "geometry_z10"
