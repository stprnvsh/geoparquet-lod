# geoparquet-lod-loader

Full-WASM **GeoParquet-LOD** reader for the browser and Node — built to load multi-scale
vector data into **deck.gl**, **kepler.gl**, and **MapLibre** with zero server, zero tiles,
and zero client-side simplification.

It reads files produced by the [GeoParquet-LOD](../) writer: a strict GeoParquet superset
that **bakes** the spatial index (`rtree_scale`), per-feature visibility, and multiple
geometry-LOD columns at write time. The loader *uses* those baked artifacts instead of
rebuilding an index in the browser — so opening a file is near-instant and panning/zooming
is a metadata-driven partial read.

```
 GeoParquet-LOD file ──▶  WASM core (Rust)  ──▶  GPU binary  ──▶  deck.gl / kepler / MapLibre
   (snappy/gzip)         parquet decode            (zero-copy
                         rtree_scale descent        Float64Array)
                         scale selection
                         WKB → binary transcode
```

Everything heavy runs in **one WASM module, in one memory space**: parquet column decode,
the fused space+scale index descent, and the WKB→GPU-binary transcode. JS only fetches bytes
and wires the result to your renderer.

## Install

```bash
npm install geoparquet-lod-loader
# peer deps, as needed by the adapter you use:
npm install @deck.gl/layers maplibre-gl
```

## Quick start — deck.gl

```js
import { GPLODSource } from "geoparquet-lod-loader";
import { makeDeckLayer } from "geoparquet-lod-loader/deckgl";
import { PathLayer } from "@deck.gl/layers";

const source = await GPLODSource.fromUrl("https://cdn.example.com/winterthur_lod.geoparquet");

// On every view change, query the source at the current viewport + zoom:
function layerFor(viewState) {
  const { longitude, latitude, zoom } = viewState;
  const result = source.query({
    bbox: bboxAround(longitude, latitude, zoom), // your viewport rect
    zoom,
    attributes: ["type"],
  });
  // result.binary is deck.gl-ready (positions + startIndices). Color by attribute:
  const palette = { "highway.motorway": [232, 68, 44], "highway.secondary": [240, 160, 32] };
  return makeDeckLayer(result, {
    PathLayer,
    id: "roads",
    width: 1.5,
    color: (i) => palette[result.attributes.type[i]] || [127, 191, 127],
  });
}
```

Zoom out → the source returns only `high`-importance roads via the simplified `geometry_z10`
column; zoom in → it adds medium, then all roads at full resolution. The 49k connection lines
never leave the file. **One fetch, every zoom level.**

## API

### `GPLODSource`
- `await GPLODSource.fromUrl(url)` / `fromBytes(uint8array)` — load a file (WASM parses the footer).
- `source.bounds()` → `[minx, miny, maxx, maxy]` (from the covering column).
- `source.geometryType` → `'point' | 'line' | 'polygon'`.
- `source.geomColumnForScale(scale)` → the geometry-LOD column for a scale.
- `source.selectRows({ bbox, zoom | scale })` → `Uint32Array` of visible row indices (fused descent).
- `source.query({ bbox, zoom | scale, attributes })` → `{ count, rows, scale, zoom, geomColumn, geometryType, binary, attributes }`.
  - `binary` is `{ type, positions, startIndices, length }` (line) / `{ positions }` (point) / polygon indices — deck.gl binary shape.

### Helpers
- `zoomToScale(zoom)` / `scaleToZoom(scale)` — Web-Mercator (WMTS) scale-denominator mapping.
- `init(wasmInput?)` — initialise the WASM (browsers auto-resolve; in Node pass the `.wasm` bytes).

### Adapters
- `geoparquet-lod-loader/deckgl` — `makeDeckLayer(result, opts)`, `toBinaryData(result)`, `GPLODDeckController`.
- `geoparquet-lod-loader/kepler` — `toKeplerDataset(source, { bbox, zoom, attributes })`.
- `geoparquet-lod-loader/maplibre` — `attachMapLibre(map, source, opts)` (self-updating GeoJSON source).
- `geoparquet-lod-loader/wkb` — `wkbToGeoJSON`, `resultToFeatureCollection` (for GeoJSON consumers).

## Planet scale

A single planet file is **not** the GP-LOD model. Earth-scale data is **sharded** across many
regional GP-LOD files, each carrying its own `rtree_scale` (format §7.4.1); a catalog (STAC)
routes a viewport to the shards it touches. The loader is the per-shard engine, and ships both
layers of pruning:

### 1. Cross-shard routing — `GPLODCollection` (`/collection`, `/stac`)

```js
import { GPLODCollection } from "geoparquet-lod-loader/collection";

// from a STAC API, a static STAC catalog, or an explicit shard list:
const coll = await GPLODCollection.fromCatalog("https://…/catalog.json");
const result = await coll.query({ bbox, zoom, attributes: ["type"] });
// only the shards intersecting `bbox` are fetched; per-shard binaries are merged into one.
```

`coll.route(bbox)` returns the intersecting shards; a corner viewport touches a fraction of them
and the rest are never fetched. `query()` lazily loads + caches each shard's `GPLODSource`,
queries it at the viewport + zoom, and concatenates the GPU binaries (positions + startIndices
re-based) into a single deck.gl layer.

### 2. In-shard byte-range streaming — `GPLODStreamSource` (`/streaming`)

```js
import { GPLODStreamSource } from "geoparquet-lod-loader/streaming";

const src = await GPLODStreamSource.fromUrl("https://…/shard.geoparquet", {
  concurrency: 6,             // parallel range fetches per query (default 6)
  cacheBytes: 256 * 1024 ** 2 // cross-query LRU byte cache (default 256 MiB; 0 disables)
});
const ctl = new AbortController();
const r = await src.query({ bbox, zoom, attribute: "type", signal: ctl.signal });
// r.rowGroupsFetched / r.rowGroupsTotal · r.bytesFetched · r.bytesCached · r.requests · r.pruning
```

Bootstrap is a suffix range request (file size from `Content-Range`) + the footer. WASM parses
the footer and exposes per-row-group **bbox + scale statistics** and byte ranges; the reader
prunes row groups by viewport + scale and fetches only the surviving column chunks, then decodes +
selects them in WASM. The full file (and the index blob) is never downloaded. Requires an
HTTP server that honours `Range` (S3, most CDNs, object storage) — a host that answers range
requests with `200` + the full body is rejected loudly instead of silently downloading the file.

Cloud-latency behaviour (S3 & friends):

- **Parallel fetches** — the surviving byte spans are requested with up to `concurrency` ranged
  GETs in flight, instead of one round-trip at a time.
- **LRU byte cache** — fetched column chunks are kept (keyed by byte range, `cacheBytes` budget),
  so pans/zooms over the same area are served from memory; a repeated viewport query costs zero
  network. `r.bytesCached` reports how much of a query came from the cache.
- **`signal`** — pass an `AbortSignal` to cancel a stale in-flight query when the view moves on.
- **`prefetch()`** — `src.prefetch({ bbox, zoom, attribute, signal })` warms the byte cache in
  the background (no decode) for a padded viewport at the current **and next finer** LOD, so
  pans and zoom-ins render from memory instead of an empty map. Fire-and-forget after each
  render; abort it when the view changes.
- **`tile_pyramid` pruning** — files written with `output.tile_pyramid: true` embed a
  `{z}/{x}/{y}` → row-group directory (GPLD kind 18). The reader fetches it lazily (once) and
  resolves the viewport's row groups by tile lookup instead of a linear stats scan, re-verifying
  candidates against footer stats; outside the directory's zoom range it falls back to the scan.
  `r.pruning` is `"tile_pyramid"` or `"stats_scan"`.

## Compression

The WASM parquet reader uses **pure-Rust codecs (snappy, gzip)** so it has no C toolchain
dependency. Write GP-LOD files for the WASM path with `compression: "snappy"` (the writer's
`output.compression`). ZSTD files are still valid GeoParquet and readable by every other tool;
in-WASM ZSTD (via a pure-Rust decoder) is on the roadmap.

## Build

```bash
npm run build:wasm     # wasm-pack build --target web (pkg-web) + nodejs (pkg-node)
npm run verify         # runs the Node verification harnesses against a real file
```

Requires the Rust toolchain + `wasm-pack` and the `wasm32-unknown-unknown` target.

## Roadmap

- Byte-range row-group pruning for in-shard cloud-native streaming (footer-only bootstrap).
- In-WASM ZSTD (pure-Rust decoder).
- GeoArrow output path for `@geoarrow/deck.gl-geoarrow` and native kepler.gl GeoArrow.
- Web Worker harness (off-main-thread decode/transcode).

## License

Apache-2.0.
