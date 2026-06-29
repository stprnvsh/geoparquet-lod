"""M6 — on-the-fly MVT shim + PMTiles export (serve unaware MVT/MapLibre clients)."""
import numpy as np
import geopandas as gpd
import mapbox_vector_tile
import pytest
from shapely.geometry import Point

from geoparquet_lod import write
from geoparquet_lod.index.tile_pyramid import _tile_x, _tile_y
from geoparquet_lod.pmtiles_export import export_pmtiles, tile_mvt
from geoparquet_lod.reader import GPLODReader


@pytest.fixture
def gplod_src(tmp_path):
    rng = np.random.default_rng(0)
    gdf = gpd.GeoDataFrame({"cls": ["road"] * 500},
                           geometry=[Point(rng.uniform(8, 9), rng.uniform(47, 47.5)) for _ in range(500)],
                           crs="EPSG:4326")
    cfg = {"output": {"tile_pyramid": True, "row_group_rows": 100}, "descriptor": {"name": "t"},
           "selection_bands": [{"range": {"min_scale": 1, "max_scale": 1e12}, "authored_in": "sql", "sql": "TRUE"}],
           "indexes": [{"kind": "rtree_scale"}], "mode": "strict"}
    out = str(tmp_path / "src.geoparquet")
    write(gdf, cfg, out, validate=False)
    return out


def test_mvt_shim(gplod_src):
    rd = GPLODReader(gplod_src)
    z = 9
    x, y = _tile_x(8.5, z), _tile_y(47.25, z)
    mvt = tile_mvt(rd, z, x, y)
    dec = mapbox_vector_tile.decode(mvt)
    assert "gplod" in dec and len(dec["gplod"]["features"]) > 0
    # a far-away empty tile yields no bytes
    assert tile_mvt(rd, z, 0, 0) == b""


def test_pmtiles_export_roundtrip(gplod_src, tmp_path):
    from pmtiles.reader import MmapSource, Reader
    out = str(tmp_path / "out.pmtiles")
    summary = export_pmtiles(gplod_src, out, maxzoom=10)
    assert summary["tiles"] > 0
    with open(out, "rb") as f:
        r = Reader(MmapSource(f))
        h = r.header()
        assert str(h["tile_type"]).endswith("MVT")
        z = 9
        x, y = _tile_x(8.5, z), _tile_y(47.25, z)
        td = r.get(z, x, y)
        assert td and len(mapbox_vector_tile.decode(td)["gplod"]["features"]) > 0
