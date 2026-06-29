"""Mapping-spec layer — M0: scale↔zoom binding, dataset descriptor, conformance classes.

GP-LOD's native axis is a continuous **scale denominator** (§4.7/§6.1); a *map* renders at
discrete WebMercator **zoom** levels. A "full mapping spec" must (a) pin the normative binding
between the two, (b) be **self-describing** — answer "what is this, what extent, what scales /
zooms, what layers, who owns it, what CRS" before any data is fetched — and (c) declare a
conformance level. This module supplies all three from facts the writer already computes.

Everything here is **additive metadata** under `geo_lod` (`descriptor`, `conformance`); an
unaware GeoParquet reader ignores it (§9.3 unknown-keys-MUST-NOT-error).
"""
from __future__ import annotations

import math

from .scale import SENTINEL_MAX_SCALE

# WMTS GoogleMapsCompatible scale denominator at zoom 0 — the binding the WASM reader, the writer
# pipelines, and `select.rs` already use (`scale_at(z) = WMTS_SCALE_Z0 / 2**z`). NORMATIVE (§6.1).
WMTS_SCALE_Z0 = 559_082_264.0287178


def scale_at_zoom(zoom: float) -> float:
    """Scale denominator at a (continuous) WebMercator zoom."""
    return WMTS_SCALE_Z0 / (2.0 ** zoom)


def zoom_at_scale(scale: float) -> float:
    """Inverse: continuous WebMercator zoom for a scale denominator."""
    return math.log2(WMTS_SCALE_Z0 / scale) if scale > 0 else float("inf")


def _all_ranges(geo_lod: dict) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for group in ("geometric_levels", "selection_levels"):
        for item in geo_lod.get(group, []):
            r = item.get("applicable_range")
            if r:
                out.append((float(r["min_scale"]), float(r["max_scale"])))
    return out


def build_descriptor(geo_lod: dict, extent: list[float], *, info: dict | None = None) -> dict:
    """Build the self-describing dataset descriptor (TileJSON-3.0 / STAC-shaped).

    `extent` = [west, south, east, north] in the file's `canonical_crs`.  `info` carries the
    human-authored fields a writer can't infer (name/description/attribution/style/geometry_type/
    fields/layer_id).  Everything else is derived from `geo_lod` + `extent`.
    """
    info = info or {}
    ranges = _all_ranges(geo_lod)
    smin = min((a for a, _ in ranges), default=1.0)
    smax = max((b for _, b in ranges), default=SENTINEL_MAX_SCALE)
    minzoom = max(0, math.floor(zoom_at_scale(smax)))           # coarsest scale → smallest zoom
    maxzoom = math.ceil(zoom_at_scale(smin))                    # finest scale → largest zoom
    w, s, e, n = extent
    vis = next((sl.get("visibility_columns") for sl in geo_lod.get("selection_levels", [])
                if sl.get("visibility_columns")), {"min": "vis_min_scale", "max": "vis_max_scale"})
    layer = {
        "id": info.get("layer_id") or geo_lod["primary_column"],
        "geometry_type": info.get("geometry_type"),
        "primary_column": geo_lod["primary_column"],
        "geometric_level_columns": [g["column"] for g in geo_lod.get("geometric_levels", [])],
        "visibility_columns": vis,
        "cell_columns": [d["column"] for d in geo_lod.get("dggs", [])],
        "fields": info.get("fields", {}),
        "minzoom": minzoom,
        "maxzoom": maxzoom,
    }
    return {
        # TileJSON-3.0-shaped, but there is NO `tiles[]` array — the endpoint IS the file URL,
        # read by partial fetch (or by the optional tile facade). Honest divergence flagged here.
        "tilejson_like": "3.0.0",
        "scheme": "gplod-partial-read",
        "name": info.get("name"),
        "description": info.get("description"),
        "attribution": info.get("attribution"),
        "crs": geo_lod.get("canonical_crs"),
        "bounds": [w, s, e, n],
        "center": [(w + e) / 2.0, (s + n) / 2.0, minzoom],
        "scale_range": {"min_scale": smin, "max_scale": smax},
        "zoom_range": {"minzoom": minzoom, "maxzoom": maxzoom},
        "scale_binding": {"convention": "wmts_google_maps_compatible", "scale_at_z0": WMTS_SCALE_Z0},
        "layers": [layer],
        "style": info.get("style"),  # {url} | {inline:{...}} | None
    }


def descriptor_is_valid(descriptor: dict | None) -> bool:
    """A descriptor satisfies the Mapping class iff it carries extent + scale range + binding."""
    if not descriptor:
        return False
    b = descriptor.get("bounds")
    return (isinstance(b, list) and len(b) == 4
            and bool(descriptor.get("scale_range"))
            and descriptor.get("scale_binding", {}).get("convention") == "wmts_google_maps_compatible"
            and bool(descriptor.get("layers")))


def conformance_class(geo_lod: dict) -> str:
    """Highest conformance class the metadata satisfies (§8): core < extended < mapping.

    - **core**: a valid GP-LOD file (geo_lod + LOD columns) — opens everywhere.
    - **extended**: also ships an embedded index and/or portable AST / SQL selection.
    - **mapping**: also self-describing (valid `descriptor` with the scale↔zoom binding), so a
      map client can discover and render it without out-of-band knowledge.
    """
    if descriptor_is_valid(geo_lod.get("descriptor")):
        return "mapping"
    has_index = bool(geo_lod.get("indexes"))
    has_predicate = any(sl.get("predicate_ast") or sl.get("predicate_sql")
                        for sl in geo_lod.get("selection_levels", []))
    return "extended" if (has_index or has_predicate) else "core"
