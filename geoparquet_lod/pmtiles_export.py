"""Serve the unaware MVT / MapLibre world — M6: on-the-fly MVT shim + PMTiles export.

GP-LOD's single file is the source of truth; this produces **derived, throwaway** tile artifacts
for clients that only speak Mapbox Vector Tiles. `tile_mvt()` answers one `{z,x,y}` by running the
existing partial-read query (pick the LOD geometry column for the tile's zoom via the M0 scale↔zoom
binding, filter rows by bbox + visibility) and encoding the result as MVT. `export_pmtiles()` bakes
all non-empty tiles over the descriptor's zoom range into a PMTiles v3 archive.
"""
from __future__ import annotations

import mapbox_vector_tile

from .index.tile_pyramid import _tile_x, _tile_y, tile_bounds
from .mapping import scale_at_zoom
from .reader import GPLODReader


def tile_mvt(reader: GPLODReader, z: int, x: int, y: int, *, layer: str = "gplod",
             extent: int = 4096) -> bytes:
    """Encode tile {z,x,y} as MVT bytes from a GP-LOD reader (the on-the-fly shim)."""
    w, s, e, n = tile_bounds(z, x, y)
    scale = scale_at_zoom(z)
    gdf = reader.query((w, s, e, n), scale)          # picks the LOD geom column + filters rows
    if gdf is None or len(gdf) == 0:
        return b""
    geom_name = gdf.geometry.name
    feats = [{"geometry": g, "properties": {k: r[k] for k in gdf.columns if k != geom_name}}
             for g, (_, r) in zip(gdf.geometry, gdf.iterrows()) if g is not None and not g.is_empty]
    if not feats:
        return b""
    return mapbox_vector_tile.encode(
        [{"name": layer, "features": feats}],
        default_options={"quantize_bounds": (w, s, e, n), "extents": extent})


def export_pmtiles(gplod_path: str, pmtiles_path: str, *, layer: str = "gplod",
                   minzoom: int | None = None, maxzoom: int | None = None,
                   max_tiles: int = 100_000) -> dict:
    """Bake a PMTiles v3 archive of MVT tiles from a GP-LOD file.  Returns a small summary."""
    from pmtiles.tile import Compression, TileType, zxy_to_tileid
    from pmtiles.writer import Writer

    rd = GPLODReader(gplod_path)
    desc = rd.descriptor() or {}
    zr = desc.get("zoom_range", {})
    z0 = minzoom if minzoom is not None else int(zr.get("minzoom", 0))
    z1 = maxzoom if maxzoom is not None else min(int(zr.get("maxzoom", z0 + 6)), z0 + 8)
    w, s, e, n = desc.get("bounds", [-180, -85.05, 180, 85.05])

    tiles: dict[int, bytes] = {}
    written = 0
    for z in range(z0, z1 + 1):
        for x in range(_tile_x(w, z), _tile_x(e, z) + 1):
            for yy in range(_tile_y(n, z), _tile_y(s, z) + 1):
                data = tile_mvt(rd, z, x, yy, layer=layer)
                if data:
                    tiles[zxy_to_tileid(z, x, yy)] = data
                    written += 1
                    if written >= max_tiles:
                        break
            if written >= max_tiles:
                break
        if written >= max_tiles:
            break

    with open(pmtiles_path, "wb") as fh:
        writer = Writer(fh)
        for tid in sorted(tiles):                    # PMTiles requires ascending tile-id order
            writer.write_tile(tid, tiles[tid])
        header = {
            "tile_type": TileType.MVT, "tile_compression": Compression.NONE,
            "min_zoom": z0, "max_zoom": z1,
            "min_lon_e7": int(w * 1e7), "min_lat_e7": int(s * 1e7),
            "max_lon_e7": int(e * 1e7), "max_lat_e7": int(n * 1e7),
            "center_zoom": z0, "center_lon_e7": int((w + e) / 2 * 1e7), "center_lat_e7": int((s + n) / 2 * 1e7),
        }
        meta = {"name": desc.get("name") or "gplod", "attribution": desc.get("attribution") or "",
                "vector_layers": [{"id": layer, "minzoom": z0, "maxzoom": z1}]}
        writer.finalize(header, meta)
    return {"tiles": written, "minzoom": z0, "maxzoom": z1, "path": pmtiles_path}
