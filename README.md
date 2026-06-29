# GeoParquet-LOD

**Multi-scale level-of-detail for vector data — without tiling.**

GeoParquet-LOD (GP-LOD) is a backward-compatible extension to [OGC GeoParquet](https://geoparquet.org/)
that bakes multi-scale rendering decisions into the file at write time, so a map client can
draw large vector datasets at any zoom by **metadata-driven partial reads alone** — no vector
tiles, no tile server, no client-side simplification — while keeping the full attribute table
queryable and the primary geometry full-resolution.

> GeoParquet's missing piece is multi-scale LOD. Without tiling, the columns stay
> independently addressable — so you can carry several geometry LODs and per-feature
> visibility as columns over one shared row set, then let the reader prune row groups by
> bbox + visibility statistics for the viewport **and** pick the geometry-LOD column matching
> the scale. One file, one row set; the reader fetches only the rows and the resolution it needs.

Every GP-LOD file is a **valid GeoParquet file** (strict superset): an unaware reader
(ArcGIS Pro, DuckDB, GDAL, GeoPandas) opens it and gets the correct full-resolution dataset,
ignoring the LOD machinery.

---

## What's in this repo

| | |
|---|---|
| **[`geoparquet-lod-spec.md`](geoparquet-lod-spec.md)** | The format specification (the `geo_lod` metadata key, geometric + semantic LOD, the `rtree_scale` index, the agreement invariants). |
| **[`geoparquet-lod-writer-spec.md`](geoparquet-lod-writer-spec.md)** | The writer specification (the normative pipeline, conformance classes). |
| **[`geoparquet_lod/`](geoparquet_lod/)** | **Python reference implementation** — writer, partial-read reader, `rtree_scale` index, conformance validator, CLI. |
| **[`gplod-loader/`](gplod-loader/)** | **Full-WASM reader** (Rust → WASM) for **deck.gl / kepler.gl / MapLibre**, with byte-range streaming and STAC multi-shard routing. |
| **[`gplod-loader/demo/`](gplod-loader/demo/)** | An interactive Vite + React + deck.gl map demonstrating zoom-driven LOD and viewport-tight streaming. |

---

## The model: two LOD axes over one shared row set

GP-LOD addresses two orthogonal level-of-detail axes, both expressed as **ordinary Parquet
columns** over the *same* rows:

1. **Geometric LOD** — *which vertices.* Multiple simplified geometry columns
   (`geometry_z10`, `geometry_z13`, …); the reader picks the column whose scale range contains
   the viewport scale. The primary geometry column stays full-resolution and standard-encoded.
2. **Semantic LOD (selection)** — *which features draw at all.* Two baked numeric columns
   `vis_min_scale` / `vis_max_scale` per row (a feature is visible at scale `S` iff
   `vis_min_scale ≤ S < vis_max_scale`). Authored once as SQL/AST/columns and materialized into
   a strict three-tier ladder (baked columns → portable AST → DuckDB SQL) that must agree.

Because both axes are columns over one row set (the **shared-rows invariant**), selecting a
geometric level is *choosing a column*, selecting features is *filtering rows*, and the full
attribute table is read from the same row regardless of LOD. This is what keeps it a clean
columnar model rather than a tiling system — and what lets it serve dumb readers, smart LOD
readers, and analytics from one artifact.

An optional embedded **`rtree_scale`** index (a packed R-tree over 3-D boxes
`(minx,miny,maxx,maxy,min_scale,max_scale)`) fuses spatial and scale pruning in one descent. It
lives in footer-external bytes, so unaware readers never touch it.

See the [spec](geoparquet-lod-spec.md) for the full normative details.

---

## Pluggable engines — choose any method

Simplification, ordering, indexing and DGGS are **declared, open identifiers** (§5.3, §6.4, §7.4):
a *method* names an algorithm, an *engine* is a tested implementation, and you pick the engine
(`method_params.engine` / `ordering.engine` / per-index `engine`). Each engine wraps a tested
reference library rather than a bespoke port; an engine whose library isn't installed is simply
unavailable (strict mode fails loud, best-effort substitutes — §8.4). Defaults are pure-pip;
native engines (C++ via pybind11, Rust via pyo3) register as optional accelerators.

| Layer | Methods | Engines (default first) |
|---|---|---|
| **Geometric simplification** | `douglas_peucker` | `geos` (shapely) · `psimpl` (C++) · `rust` (geo) |
| | `visvalingam` / `_whyatt` | `simplification` (rust geo) · `rust` |
| | `reumann_witkam`, `opheim`, `lang` | `psimpl` (C++ reference) |
| | `zhao_saalfeld` | `cpp` (clean-room sleeve) |
| **Ordering curve** (row sort key) | `hilbert`, `z`/`morton` | `numpy` · `rust` (lindel) |
| | `geohash`, `s2`, `h3` | python ref · rust (geohash / s2 / h3o) |
| **DGGS cell columns** | `s2`, `h3`, `geohash` | s2sphere/h3-py/python-geohash · rust (s2 / h3o) |
| **Embedded index** | `rtree_scale` (scale-fused, WASM-read) | `numpy` |
| | `hilbert_rtree`, `kdtree` | `geo-index` (flatbush bytes) |
| | `grid` | `numpy` |
| | `quadtree`, `hilbert_range` | *reserved (no builder yet)* |

The Rust/Python engines for a DGGS system produce **identical** cell ids (e.g. `h3o` ≡ `h3-py`),
so engine choice is a pure speed/packaging trade-off, never a change in meaning.

```python
config = {
    "ordering": {"curve": "h3", "resolution": 9, "engine": "h3o"},   # any curve, any engine
    "geometric_levels": [
        {"column": "geometry_z10", "range": {"min_scale": 1e5, "max_scale": 1e12},
         "method": "visvalingam", "method_params": {"tolerance": 40.0, "engine": "rust"}},
    ],
    "cell_columns": [                                                 # DGGS cell-id columns
        {"column": "s2_13", "system": "s2", "resolution": 13},
        {"column": "h3_8",  "system": "h3", "resolution": 8},
    ],
    "indexes": [
        {"kind": "rtree_scale"},                                     # scale-fused (browser reader)
        {"kind": "hilbert_rtree", "engine": "geo-index"},            # flatbush packed R-tree
        {"kind": "kdtree"}, {"kind": "grid", "params": {"nx": 64, "ny": 64}},
    ],
}
```

Native engines are optional. Build them in-place for speed:

```bash
bash geoparquet_lod/_csrc/build.sh    # C++ (psimpl + Zhao–Saalfeld sleeve)  → needs a C++ compiler + pybind11
bash geoparquet_lod/_rs/build.sh      # Rust (geo, lindel, h3o, s2)          → needs cargo
# or `pip install .` builds both via setuptools + setuptools-rust
```

---

## Quickstart

### 1 · Create a GP-LOD file (Python)

```bash
pip install -e .            # installs the geoparquet_lod package + deps
```

```python
import geopandas as gpd
from geoparquet_lod import write, GPLODReader, validate_file

gdf = gpd.read_file("roads.gpkg")

config = {
    "output": {"canonical_crs": "EPSG:4326", "simplification_crs": "EPSG:3857",
               "row_group_rows": 4000, "compression": "snappy"},
    "ordering": {"curve": "hilbert", "sort_point": "centroid"},
    # half-open [min_scale, max_scale); coarsest band uses a finite sentinel (§4.7)
    "selection_bands": [
        {"range": {"min_scale": 100000, "max_scale": 1e12}, "authored_in": "sql",
         "sql": "type IN ('highway.motorway','highway.primary')"},
        {"range": {"min_scale": 10000, "max_scale": 100000}, "authored_in": "ast",
         "ast": {"op": "in", "column": "element", "values": ["edge", "node"]}},
        {"range": {"min_scale": 1, "max_scale": 10000}, "authored_in": "sql", "sql": "TRUE"},
    ],
    "geometric_levels": [
        {"column": "geometry_z10", "range": {"min_scale": 100000, "max_scale": 1e12},
         "method": "douglas_peucker", "method_params": {"tolerance": 40.0}},
    ],
    "indexes": [{"kind": "rtree_scale", "params": {"node_size": 16}}],
    "mode": "strict",
}

write(gdf, config, "roads.gplod.parquet")   # validates on write
validate_file("roads.gplod.parquet")        # all agreement invariants
```

CLI: `gplod build config.yaml input.gpkg output.parquet` · `gplod validate output.parquet` · `gplod info output.parquet`.

### 2 · Read it in the browser (deck.gl)

```bash
cd gplod-loader && npm run build:wasm        # builds crate/pkg-web + pkg-node (needs Rust + wasm-pack)
```

```js
import { GPLODStreamSource } from "geoparquet-lod-loader/streaming";
import { makeDeckLayer } from "geoparquet-lod-loader/deckgl";
import { PathLayer } from "@deck.gl/layers";

const src = await GPLODStreamSource.fromUrl("https://cdn.example.com/roads.gplod.parquet");
// on each view change — fetches only the viewport's row groups + the needed columns:
const result = await src.query({ bbox, zoom, attribute: "type" });
const layer = makeDeckLayer(result, { PathLayer, color: i => palette[result.attributes.type[i]] });
```

The WASM core (Rust) does the parquet decode, scale selection, and zero-copy `WKB → Float64Array`
transcode; the JS layer does HTTP byte-range fetching and the deck.gl / kepler.gl / MapLibre glue.

### 3 · Run the interactive demo

```bash
# 1) bake any vector file into the demo's GP-LOD file:
PYTHONPATH=. python examples/build_for_demo.py /path/to/your.geoparquet gplod-loader/demo/public/data.geoparquet
# 2) run the map:
cd gplod-loader/demo && npm install && npm run dev    # open http://localhost:5173
```

Zoom and pan: the HUD shows the active LOD column and, live, how few row groups / bytes each
view fetches. See [`gplod-loader/demo/README.md`](gplod-loader/demo/README.md).

---

## Cloud-native reads: it fetches only what the viewport needs

The loader is a streaming reader. Opening a file reads only the **footer** (a few hundred KB);
each query then:

- **prunes row groups by viewport + scale** using the footer's per-row-group bbox + visibility
  statistics (small row groups → fine-grained spatial pruning), and
- **fetches only the needed columns** of the surviving row groups (the chosen geometry-LOD
  column + bbox + visibility + requested attributes), as coalesced HTTP byte-range requests.

Measured on a real **84 MB, 445k-feature** road network (Barcelona AMB), 100 row groups:

| View | Row groups fetched | Bytes | % of file |
|---|---|---|---|
| open (footer only) | — | 0.62 MB | <1% |
| whole city, zoomed out | 98/101 | 14.5 MB | 17% (simplified column) |
| district | 32/101 | 12 MB | 14% |
| neighborhood | 6/101 | 2.25 MB | **3%** |
| a few blocks | 3/101 | 1.14 MB | **1%** |

The whole file (and the index blob) is never downloaded. For planet scale, shard into many
regional GP-LOD files and route a viewport to the shards it touches with a STAC catalog
(`GPLODCollection`); within a shard, the per-row-group + per-column streaming above applies.

---

## Status

- **Spec:** `0.1.1-draft` — not stable, subject to change before a stable release.
- **Python reference (`geoparquet_lod`):** writer + reader + validator + CLI, with pluggable
  simplification / ordering / DGGS / index engines (pure-pip defaults + optional C++ & Rust
  native accelerators). `pytest` → 106 tests pass.
- **WASM loader (`gplod-loader`):** writer-output reader, `rtree_scale` descent, WKB→GPU
  transcode, full-WASM parquet decode (snappy/gzip), byte-range streaming, STAC routing,
  deck.gl / kepler.gl / MapLibre adapters. Node verification suite + Rust unit test pass.

This is a draft for review and a working reference, not a stabilized standard.

---

## Repo layout

```
geoparquet-lod/
├── geoparquet-lod-spec.md          # format spec
├── geoparquet-lod-writer-spec.md   # writer spec
├── pyproject.toml                  # also builds the native extensions (setuptools-rust + pybind11)
├── geoparquet_lod/                 # Python reference: writer, reader, validator, CLI
│   ├── geometric.py                # simplification engine registry (shapely/psimpl/rust)
│   ├── ordering.py · cells.py      # ordering-curve + DGGS cell-id engine registries
│   ├── index/ (builders.py, …)     # index-kind builder registry (rtree_scale, geo-index, grid)
│   ├── _csrc/                      # C++ extension (pybind11): psimpl + Zhao–Saalfeld sleeve
│   └── _rs/                        # Rust extension (pyo3): geo, lindel, h3o, s2
├── tests/                          # pytest (106)
├── examples/                       # build_for_demo.py, winterthur_build.py, shard_winterthur.py, …
└── gplod-loader/                   # full-WASM reader (npm: geoparquet-lod-loader)
    ├── crate/                      # Rust → wasm-pack (pkg-web, pkg-node)
    ├── src/                        # JS: GPLODSource, GPLODStreamSource, GPLODCollection, adapters
    ├── examples/                   # Node verification harnesses
    └── demo/                       # Vite + React + deck.gl map
```

---

## Relationship to OGC GeoParquet

GP-LOD is an **adjacent project** — a strict, backward-compatible superset of GeoParquet
(1.1 / 2.0). It is **not affiliated with or endorsed by** the OGC GeoParquet working group. The
embedded-index framing tracks the in-progress discussion in OGC GeoParquet issue
[#279](https://github.com/opengeospatial/geoparquet/issues/279) and may change.

## License

Apache-2.0.
