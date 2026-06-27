# GeoParquet-LOD demo — load → create → visualize

An end-to-end example: take a (large) vector file, **bake** it into a GeoParquet-LOD file,
and render it on an interactive map where zoom drives level-of-detail — all read in the
browser by the WASM loader, no tiles, no server.

```
 large source file ──▶  Python writer  ──▶  data.geoparquet  ──▶  Vite + deck.gl  ──▶  map
   (.geoparquet/.gpkg/    (bakes LOD:        (strict GeoParquet    (GPLODSource +
    .shp/…)                geometry levels,   superset, snappy)      WASM partial reads)
                           visibility cols,
                           rtree_scale index)
```

## 1. Create the GP-LOD file

From the repo root (so `geoparquet_lod` is importable), with the Python deps installed
(`pip install -e .` in the repo root):

```bash
# defaults to ~/Downloads/winterthur.geoparquet -> demo/public/data.geoparquet
PYTHONPATH=. python examples/build_for_demo.py

# …or point it at YOUR large file (any GeoParquet / GeoPackage / Shapefile):
PYTHONPATH=. python examples/build_for_demo.py /path/to/big_roads.geoparquet \
    gplod-loader/demo/public/data.geoparquet
```

A road network (a `type` column with `highway.*`/`railway.*`) gets the cumulative
high/medium/low zoom logic; any other dataset gets geometric-LOD simplification by zoom.
The WASM reader needs **snappy** compression (the script sets it).

## 2. Run the map

```bash
cd gplod-loader/demo
npm install      # installs deck.gl + maplibre, and the loader via file:..
npm run dev      # open the printed http://localhost:5173
```

Build the WASM first if you haven't: from `gplod-loader/`, run `npm run build:wasm`
(`crate/pkg-web` must exist — it's what the loader imports).

## What you'll see

- Zoom out → only major roads (motorway/trunk/primary), drawn from the **simplified**
  `geometry_z10` column. The HUD shows the active LOD column and feature count.
- Zoom in → secondary/tertiary appear, then the full local network at full resolution.
- The ~49k SUMO connection lines never draw — that's the selection axis at work.

Every pan/zoom is a metadata-driven query in WASM (`source.query({ bbox, zoom })`) over a
single file: the baked `rtree_scale` index is descended, the visible rows are selected by
scale, and the right geometry-LOD column is transcoded to deck.gl binary — zero-copy.

For cloud-native streaming (don't download the whole file) swap `GPLODSource.fromUrl` for
`GPLODStreamSource.fromUrl` (`geoparquet-lod-loader/streaming`); for many files behind a
STAC catalog use `GPLODCollection` (`geoparquet-lod-loader/collection`).
