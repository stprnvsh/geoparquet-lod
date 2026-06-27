"""Render the cumulative zoom selection from the winterthur GP-LOD file (4 panels).

Each panel reads ONLY the rows GP-LOD says are visible at that zoom (via the rtree_scale
index) and draws the geometry column GP-LOD selects for that scale.  Proves the core tech
on real data: connection geometry vanishes, roads appear cumulatively by category.

Run:  PYTHONPATH=. python examples/winterthur_viz.py
"""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import shapely
from matplotlib.collections import LineCollection

from geoparquet_lod import GPLODReader

OUT_PARQUET = "/Users/pranavsateesh/Downloads/winterthur_lod.geoparquet"
OUT_PNG = "/Users/pranavsateesh/Downloads/winterthur_lod_preview.png"

HIGH = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "tunnel"}
MEDIUM = {"secondary", "secondary_link", "tertiary", "tertiary_link"}
LOW = {"residential", "living_street", "unclassified"}
COLORS = {"high": "#e8442c", "medium": "#f0a020", "low": "#7fbf7f"}
WIDTHS = {"high": 1.4, "medium": 0.8, "low": 0.4}


def category(t: str) -> str:
    suf = t.split(".")[-1]
    if t.startswith("railway.") or suf in HIGH:
        return "high"
    if suf in MEDIUM:
        return "medium"
    return "low"


def scale_at(z): return 559082264.0287178 / (2 ** z)


def main():
    r = GPLODReader(OUT_PARQUET)
    table = r.table
    all_types = table.column("type").to_numpy(zero_copy_only=False)
    import json
    bbox_col = r._bbox_col_name()
    st = table.column(bbox_col).combine_chunks()
    bounds = np.column_stack([st.field(k).to_numpy(zero_copy_only=False)
                              for k in ("xmin", "ymin", "xmax", "ymax")])
    viewport = (bounds[:, 0].min(), bounds[:, 1].min(), bounds[:, 2].max(), bounds[:, 3].max())

    panels = [(6, "High  (zoom<10)\nhigh only"),
              (11, "Medium  (zoom 10-12)\n+ secondary/tertiary"),
              (14, "Low  (zoom 13-14)\n+ residential (all roads)"),
              (16, "VLow  (zoom 15+)\nall roads, full-res")]

    fig, axes = plt.subplots(2, 2, figsize=(13, 11), facecolor="#0e1116")
    for ax, (z, title) in zip(axes.ravel(), panels):
        s = scale_at(z)
        rows = r.select_rows(viewport, s, use_index=True)
        geom_col = r.geom_column_for_scale(s)
        wkb = table.column(geom_col).take(rows).to_numpy(zero_copy_only=False)
        geoms = shapely.from_wkb(wkb)
        types = all_types[rows]

        segs, cols, lws = [], [], []
        for g, t in zip(geoms, types):
            if g is None or g.is_empty:
                continue
            cat = category(t)
            segs.append(np.asarray(g.coords))
            cols.append(COLORS[cat])
            lws.append(WIDTHS[cat])
        ax.add_collection(LineCollection(segs, colors=cols, linewidths=lws))
        ax.set_xlim(viewport[0], viewport[2])
        ax.set_ylim(viewport[1], viewport[3])
        ax.set_aspect("equal")
        ax.set_facecolor("#0e1116")
        ax.set_xticks([]); ax.set_yticks([])
        ax.set_title(f"{title}\n1:{int(s):,}  ·  {len(rows):,} of 56,020 features drawn",
                     color="#e6e6e6", fontsize=11, pad=8)
        for spine in ax.spines.values():
            spine.set_color("#333")

    fig.suptitle("Winterthur — GeoParquet-LOD cumulative road selection by zoom\n"
                 "(one file; each panel is a metadata-driven partial read — 49,420 connection lines never drawn)",
                 color="#f5f5f5", fontsize=14)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(OUT_PNG, dpi=130, facecolor=fig.get_facecolor())
    print(f"wrote {OUT_PNG}")


if __name__ == "__main__":
    main()
