"""GP-LOD reader — partial-read selection by scale + viewport (§9, §W12).

Demonstrates the reader contract: pick the geometric level column for the scale, filter
rows by the Tier-1 half-open interval and the bbox covering, optionally descend the
``rtree_scale`` index.  (For clarity this reference reader materialises the table and
filters; a production reader would issue byte-range reads per surviving row group.)
"""
from __future__ import annotations

import numpy as np
import pyarrow.parquet as pq
import shapely

from . import metadata as meta_mod
from .index import framing, rtree_scale
from .scale import ScaleRange
from .selection import VIS_MAX, VIS_MIN


class GPLODReader:
    def __init__(self, path: str):
        self.path = path
        with open(path, "rb") as fh:
            self.bytes = fh.read()
        self.geo_lod = meta_mod.read_geo_lod(self.bytes)
        if self.geo_lod is None:
            raise ValueError("not a GP-LOD file (no geo_lod metadata)")
        self.primary = self.geo_lod["primary_column"]
        self._table = None

    # ------------------------------------------------------------------ helpers
    @property
    def table(self):
        if self._table is None:
            self._table = pq.read_table(self.path)
        return self._table

    def geom_column_for_scale(self, s: float) -> str:
        """Pick the geometric level column for scale S, else the primary (§5.5)."""
        for lvl in self.geo_lod.get("geometric_levels", []):
            if ScaleRange.from_dict(lvl["applicable_range"]).contains(s):
                return lvl["column"]
        return self.primary

    def descriptor(self) -> dict | None:
        """Self-describing dataset descriptor (M0): bounds, scale/zoom range, layers, … or None."""
        return self.geo_lod.get("descriptor")

    def conformance(self) -> str:
        """Declared conformance class: 'core' | 'extended' | 'mapping' (§8)."""
        from . import mapping as _m
        return self.geo_lod.get("conformance") or _m.conformance_class(self.geo_lod)

    def geom_column_for_zoom(self, zoom: float) -> str:
        """Pick the geometric level column for a WebMercator zoom (M0 scale↔zoom binding)."""
        from . import mapping as _m
        return self.geom_column_for_scale(_m.scale_at_zoom(zoom))

    def tile_row_groups(self, z: int, x: int, y: int) -> list[int]:
        """Row groups serving WebMercator tile {z,x,y} via the embedded tile_pyramid (M4)."""
        td = self.geo_lod.get("tiles")
        if not td:
            return []
        from .index import framing, tile_pyramid
        _, payload = framing.parse_blob(framing.extract_blob(self.bytes, td["footer_offset"], td["length"]))
        return tile_pyramid.query(payload, z, x, y)

    def _bounds(self) -> np.ndarray:
        bbox_meta = self.geo_lod  # bbox column name via geo covering
        geo = self.table.schema.metadata.get(b"geo")
        import json
        bbox_col = list(json.loads(geo)["columns"][self.primary]["covering"]["bbox"]["xmin"])[0]
        st = self.table.column(bbox_col)
        arr = st.combine_chunks()
        return np.column_stack([
            arr.field("xmin").to_numpy(zero_copy_only=False),
            arr.field("ymin").to_numpy(zero_copy_only=False),
            arr.field("xmax").to_numpy(zero_copy_only=False),
            arr.field("ymax").to_numpy(zero_copy_only=False),
        ])

    def _scales(self) -> np.ndarray:
        return np.column_stack([
            self.table.column(VIS_MIN).to_numpy(zero_copy_only=False),
            self.table.column(VIS_MAX).to_numpy(zero_copy_only=False),
        ])

    # ------------------------------------------------------------------ index
    def _index_descriptor(self, kind: str) -> dict | None:
        for d in self.geo_lod.get("indexes", []):
            if d["kind"] == kind:
                return d
        return None

    def index_query(self, viewport: tuple, scale: float) -> list[int]:
        """Row positions via rtree_scale descent (§7.4.1)."""
        desc = self._index_descriptor("rtree_scale")
        if desc is None:
            raise ValueError("file has no rtree_scale index")
        blob = framing.extract_blob(self.bytes, desc["footer_offset"], desc["length"])
        kind, payload = framing.parse_blob(blob)
        assert kind == "rtree_scale"
        tree = rtree_scale.parse(payload)
        return rtree_scale.query(tree, viewport, scale)

    # ------------------------------------------------------------------ query
    def select_rows(self, viewport: tuple, scale: float, *, use_index: bool = False) -> np.ndarray:
        if use_index and self._index_descriptor("rtree_scale"):
            return np.array(self.index_query(viewport, scale), dtype=np.int64)
        bounds = self._bounds()
        scales = self._scales()
        qminx, qminy, qmaxx, qmaxy = viewport
        overlap = ~((bounds[:, 2] < qminx) | (bounds[:, 0] > qmaxx)
                    | (bounds[:, 3] < qminy) | (bounds[:, 1] > qmaxy))
        visible = (scales[:, 0] <= scale) & (scale < scales[:, 1])
        return np.where(overlap & visible)[0]

    def query(self, viewport: tuple, scale: float, *, columns: list[str] | None = None,
              use_index: bool = False):
        """Return a GeoDataFrame of features visible at ``scale`` within ``viewport``."""
        import geopandas as gpd

        rows = self.select_rows(viewport, scale, use_index=use_index)
        geom_col = self.geom_column_for_scale(scale)
        wkb = self.table.column(geom_col).take(rows).to_numpy(zero_copy_only=False)
        geoms = shapely.from_wkb(wkb)
        data = {}
        attr_cols = columns or [
            c for c in self.table.column_names
            if c not in (self.primary, geom_col, VIS_MIN, VIS_MAX)
            and not c == self._bbox_col_name()
        ]
        for c in attr_cols:
            data[c] = self.table.column(c).take(rows).to_numpy(zero_copy_only=False)
        gdf = gpd.GeoDataFrame(data, geometry=gpd.GeoSeries(geoms), crs=self._canonical_crs())
        return gdf

    def _bbox_col_name(self) -> str:
        import json
        geo = json.loads(self.table.schema.metadata[b"geo"])
        return list(geo["columns"][self.primary]["covering"]["bbox"]["xmin"])[0]

    def _canonical_crs(self):
        cc = self.geo_lod.get("canonical_crs", {})
        if cc.get("authority") and cc.get("code"):
            return f"{cc['authority']}:{cc['code']}"
        return None

    def read_full(self):
        """Vanilla full-resolution read via the primary column — what an unaware
        GeoParquet reader sees (proves the strict-superset property, §3)."""
        import geopandas as gpd
        return gpd.read_parquet(self.path)
