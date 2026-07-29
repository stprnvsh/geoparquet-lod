# GeoParquet-LOD Specification

**Version:** 0.1.1-draft
**Status:** Draft for review. Not stable. Subject to change before the first stable 0.1.x release.
**Relationship to GeoParquet:** Strict superset. Adjacent project, not affiliated with or endorsed by the OGC GeoParquet working group.

The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT", "SHOULD", "SHOULD NOT", "RECOMMENDED", "MAY", and "OPTIONAL" in this document are to be interpreted as described in RFC 2119.

> **Changelog 0.1.0-draft → 0.1.1-draft (cross-implementation-safety pass).**
> - **Scale ranges are now half-open** `[min_scale, max_scale)` with a single fixed boundary-assignment rule (§4.7). Tier-1 stamping is reconciled to `vis_min_scale ≤ S < vis_max_scale` (§6.1). The §10 example bands are corrected.
> - **CRS fields unified** to the two-field model used by the writer spec: `canonical_crs` (output/primary-geometry CRS) and `simplification_crs` (planar tolerance CRS, provenance). The former `crs_canonical` is renamed and its meaning corrected (§4.1, §5.2, §7.4.1).
> - **`rtree_scale` tree navigation made normative**: positional child-mapping rule and per-level array offsets so the tree is descendable and validatable by an independent implementation (§7.4.1).
> - **Per-row visibility-interval contiguity and multi-band stamping** lifted from the writer spec into normative §6.3 so the rule binds reader implementers too.
> - Minor: bbox covering requirement relaxed to "covering column OR native 2.0 statistics" (§8); `best_effort` is now an explicit non-strict conformance class (§8.4); Esri/MVT scale-convention mapping note (§6.1); index-framing stability disclaimer (§7.1, §11); cold-path reader guidance (§9.2).

---

## 1. Purpose and scope

GeoParquet-LOD ("GP-LOD") defines a backward-compatible extension to GeoParquet for **multi-scale visualization of large vector datasets while preserving full attribute queryability**.

It addresses two orthogonal level-of-detail (LOD) axes:

1. **Geometric LOD** — multiple simplified representations of each feature's geometry, selectable by scale, to reduce vertex count when drawing at coarse scales.
2. **Semantic LOD (selection)** — declarative, scale-dependent rules controlling *which features are drawn at all* at a given scale, evaluated against feature attributes.

Both axes operate over the **same set of rows**. Every LOD level differs only in which columns and which rows a reader chooses to read. This invariant (§9.1) is the foundation of the format and the reason it remains a clean columnar model rather than a tiling system.

### 1.1 What GP-LOD is not (non-goals)

GP-LOD deliberately does **not**:

- Define a tiling or pyramid scheme. It is not a vector-tile replacement for planet-scale basemaps.
- Perform **feature merging / dissolution** across LOD levels (combining N fine features into 1 coarse feature). This would break the one-row-per-feature invariant (§9.1). Reserved as possible future work requiring a multi-table structure.
- Perform **geometry chunking / decomposition** (splitting one large geometry into spatially-addressable pieces). Out of scope for v0.1. The format does not preclude a future parent-id-based extension.
- Mandate any simplification algorithm, ordering curve, or spatial index structure. All are declared and pluggable (§5, §6, §7).
- Define rendering, styling, or symbology.

---

## 2. Design principles

1. **Strict superset.** Every GP-LOD file is a valid GeoParquet file. A conformant GeoParquet reader with no knowledge of GP-LOD MUST be able to read it and obtain a correct, full-resolution result using the primary geometry column. (§3)
2. **Declared, not hard-coded.** Simplification methods, ordering curves, and index kinds are recorded in metadata as open identifiers. Adding a new method/curve/index kind never breaks an existing reader. (§5, §6.4, §7.4)
3. **Graceful degradation.** Every extension degrades to something a less-capable reader handles correctly. The fallback ladders (§7.5, §6.3, §9.3) are normative.
4. **One authored intent, multiple expressions.** Selection is authored once and materialized into multiple representations (baked columns, AST, SQL) that MUST agree. The baked columns are canonical. (§6)
5. **Single agreement invariant.** Accelerators (indexes, ASTs, SQL) are never competing sources of truth. They MUST agree with ground truth (row order, geometry columns, visibility columns) or the file is malformed. (§6.3, §7.6, §4.6.2)
6. **Honest failure.** Writers fail loudly by default rather than silently substituting a different result from the one requested. (§8.4)
7. **Auditable by construction.** Every file carries a processing receipt (§4.6) recording what the writer actually did — backends, versions, executed queries, matched counts, substitutions, and a source fingerprint — so any file can be audited and reproduced. The receipt MUST NOT contradict the declarative intent (§4.6.2).

---

## 3. Relationship to GeoParquet (conformance baseline)

A GP-LOD file:

- **MUST** be a valid GeoParquet file (1.1 or 2.0). It **MUST** contain the standard `geo` metadata key with a valid `primary_column` and column metadata.
- The **primary geometry column MUST be full-resolution**, unmodified, standard-encoded (WKB or native Parquet geometry type). This is the column an unaware reader uses.
- **MUST** include all GP-LOD extension metadata under a separate Parquet file-metadata key named `geo_lod` (§4). A reader that does not recognize `geo_lod` ignores it.
- All GP-LOD extension columns (generalized geometry columns §5; visibility columns §6.1) are ordinary Parquet columns. An unaware reader ignores columns it does not reference.
- **MAY** include an embedded index blob (§7), located in file bytes outside the ranges referenced by the Parquet footer. An unaware reader never reads these bytes.

**Conformance classes:**

- **Core (writer):** produces valid GeoParquet + `geo_lod` metadata + visibility columns + Hilbert ordering + bbox covering. Geometric levels and embedded index OPTIONAL.
- **Core (reader):** reads `geo_lod`, selects a geometric level column by scale, selects rows by the **baked visibility columns** (§6.1). Need not implement AST, SQL, or any embedded index.
- **Extended (reader):** additionally implements one or more index kinds (§7.4) and/or the predicate AST (§6.4.2) and/or SQL selection (§6.4.3).

---

## 4. The `geo_lod` metadata key

The value of the `geo_lod` Parquet file-metadata key **MUST** be a UTF-8 JSON string conforming to the schema below.

### 4.1 Top-level structure

```json
{
  "version": "0.1.1",
  "primary_column": "geometry",
  "canonical_crs": { "authority": "EPSG", "code": 4326 },
  "ordering": { ... },              // §4.2
  "geometric_levels": [ ... ],      // §4.3, may be empty
  "selection_levels": [ ... ],      // §4.4, may be empty
  "indexes": [ ... ],               // §4.5, may be empty
  "processing": { ... }             // §4.6, REQUIRED
}
```

| Field | Req | Description |
|---|---|---|
| `version` | MUST | GP-LOD spec version this file targets. |
| `primary_column` | MUST | Name of the full-resolution geometry column. MUST equal the `geo` key's `primary_column`. |
| `canonical_crs` | MUST | The **output CRS** the primary geometry is written in. This is also the CRS of the bbox covering column (§8 item 4 / W4.4) and of any `rtree_scale` spatial bounds (§7.4.1). MUST equal the `geo` key's per-column `crs` for `primary_column`. The planar CRS used to interpret simplification tolerances is a *separate* concern, recorded as `processing.simplification_crs` (§4.6, §5.2). |
| `ordering` | MUST | Declares the on-disk ordering used (§4.2). |
| `geometric_levels` | MUST (array, MAY be empty) | Geometric LOD definitions (§4.3). |
| `selection_levels` | MUST (array, MAY be empty) | Semantic LOD definitions (§4.4). |
| `indexes` | MUST (array, MAY be empty) | Embedded index descriptors (§4.5). |
| `processing` | MUST | Processing provenance — the record of what the writer actually did (§4.6). |

An empty `geometric_levels` means readers always use the primary geometry. An empty `selection_levels` means all features are visible at all scales.

### 4.2 `ordering` object

```json
{
  "curve": "hilbert",            // "hilbert" | "z"/"morton" | "geohash" | "s2" | "h3" | "none"
  "sort_point": "centroid",      // "centroid" | "first_vertex" | "bbox_min"
  "engine": null,                // optional: pick an ordering engine (null = curve default)
  "resolution": null,            // optional: DGGS curve cell resolution (null = finest)
  "row_group_rows": 75000
}
```

`curve` is an **open identifier** (§2). The reference writer ships Hilbert and Morton/Z (pure
numpy), and the DGGS curves `geohash` / `s2` / `h3` (sort by cell id; an S2 id is itself
Hilbert-ordered on the sphere), each with optional native Rust engines. Ordering is transparent
to correctness — it only affects pruning quality — so a reader never needs to know the curve.

`curve` is informational; ordering is transparent to correctness and affects only pruning quality. `sort_point` declares the representative point used to sort non-point geometries. `row_group_rows` is the target row-group size used by the writer; advisory.

### 4.3 `geometric_levels[]` — geometric LOD

Each entry declares one generalized geometry column. See §5 for semantics.

```json
{
  "column": "geometry_s50k",
  "source_column": "geometry",
  "method": "visvalingam",
  "method_params": { "tolerance": 12.0, "unit": "crs_units" },
  "applicable_range": { "min_scale": 25000, "max_scale": 100000 },
  "zoom_hint": [12, 14],
  "backend": "shapely"
}
```

| Field | Req | Description |
|---|---|---|
| `column` | MUST | Name of the generalized geometry column. MUST exist in the file. |
| `source_column` | MUST | Column this level was derived from. MUST be the `primary_column` (§5.1, simplify-from-base). |
| `method` | MUST | Open identifier of the simplification method (§5.3). Informational to readers. |
| `method_params` | MUST | Parameters used. Opaque to readers; provenance only. |
| `applicable_range` | MUST | Scale-denominator range over which this level is the correct one to draw (§5.4). |
| `zoom_hint` | MAY | Web-Mercator zoom range. Advisory, explicitly projection-specific. |
| `backend` | MAY | Backend identifier that produced the level (§5.3). Provenance. |

### 4.4 `selection_levels[]` — semantic LOD

Each entry declares a scale band and the selection rule for it. See §6 for semantics and the three-tier ladder.

```json
{
  "applicable_range": { "min_scale": 50000, "max_scale": 250000 },
  "visibility_columns": { "min": "vis_min_scale", "max": "vis_max_scale" },
  "predicate_ast": {
    "op": "in", "column": "type",
    "values": ["highway.motorway","highway.trunk","highway.primary"]
  },
  "predicate_sql": "type IN ('highway.motorway','highway.trunk','highway.primary')",
  "authored_in": "sql"
}
```

| Field | Req | Description |
|---|---|---|
| `applicable_range` | MUST | Scale band this rule governs. |
| `visibility_columns` | MUST | Names of the two numeric columns carrying per-row visibility (§6.1). |
| `predicate_ast` | MAY | Structured predicate (§6.4.2). Null if the authored rule cannot be lowered to the AST grammar. |
| `predicate_sql` | MAY | DuckDB-dialect `WHERE` clause body (§6.4.3). |
| `authored_in` | MUST | `"sql"`, `"ast"`, or `"columns"`. Records the form the user authored; the others are derived. |

### 4.5 `indexes[]` — embedded index descriptors

Each entry locates and types one embedded index blob. See §7 for framing and the kind registry. Multiple entries are permitted (§7.7).

```json
{
  "kind": "hilbert_rtree",
  "footer_offset": 8192,
  "length": 7680,
  "params": { "node_size": 16 }
}
```

| Field | Req | Description |
|---|---|---|
| `kind` | MUST | Open identifier of the index structure (§7.4). |
| `footer_offset` | MUST | Bytes from the start of the Parquet footer, measured backward, to the start of this blob (§7.2). |
| `length` | MUST | Total byte length of the blob, including its header. |
| `params` | MAY | Kind-specific build parameters. |

### 4.6 `processing` object — provenance ("the receipt")

The declarative blocks (§4.3–§4.5) record **intent** — what each level/index *is*. The `processing` object records **what the writer actually did** — the executed reality. The two can diverge (e.g. a requested backend was unavailable and substituted under `best_effort`), and recording both is what makes a GP-LOD file auditable and reproducible. A writer **MUST** emit `processing`.

```json
{
  "writer": "geoparquet-lod-py 0.1.1",
  "spec_version": "0.1.1",
  "written_at": "2026-06-27T10:32:00Z",
  "mode": "strict",
  "source": {
    "format": "geoparquet",
    "path_hint": "winterthur.geoparquet",
    "input_rows": 56020,
    "input_crs": "EPSG:4326",
    "fingerprint": { "algorithm": "sha256", "value": "b21f…b9e3", "scope": "input_file" }
  },
  "ordering_applied": {
    "curve": "hilbert", "sort_point": "centroid",
    "row_groups_written": 1, "rows_per_group": [56020]
  },
  "simplification_crs": "EPSG:2056",
  "selection_bands": [
    { "applicable_range": { "min_scale": 100000, "max_scale": 1000000 },
      "executed_sql": "type IN ('highway.motorway','highway.trunk','highway.primary')",
      "matched_rows": 756, "engine": "duckdb 1.x" }
  ],
  "geometric_levels_built": [
    { "column": "geometry_s50k", "method": "visvalingam",
      "backend": "shapely/GEOS 3.x", "tolerance_crs_units": 12.0,
      "input_avg_vertices": 8.4, "output_avg_vertices": 3.1 }
  ],
  "indexes_built": [ { "kind": "hilbert_rtree", "entries": 56020 } ],
  "substitutions": []
}
```

| Field | Req | Description |
|---|---|---|
| `writer` | MUST | Writer implementation name and version. |
| `spec_version` | MUST | GP-LOD spec version implemented by the writer (MAY differ from top-level `version` if a newer writer emits an older target). |
| `written_at` | MUST | ISO-8601 UTC timestamp of writing. |
| `mode` | MUST | `"strict"` or `"best_effort"` (§8.4). |
| `source` | MUST | Provenance of the input. Contains `format`, `path_hint`, `input_rows`, `input_crs`, and `fingerprint` (§4.6.1). |
| `ordering_applied` | MUST | Curve, sort point, and **realized** row-group count/sizes actually written. |
| `simplification_crs` | MUST if any geometric level was built; else MAY | CRS geometries were simplified in. |
| `selection_bands[]` | MUST (MAY be empty) | Per band: the **executed** query, the **matched row count**, and the engine. The matched count is a sanity figure for auditors. |
| `geometric_levels_built[]` | MUST (MAY be empty) | Per built level: method, backend+version, tolerance in CRS units, and before/after average vertex counts. |
| `indexes_built[]` | MUST (MAY be empty) | Per built index: kind and entry count. |
| `substitutions[]` | MUST (MAY be empty) | Records any best-effort substitution (§8.4). Each entry: `{ "requested": …, "substituted": …, "reason": … }`. A `best_effort` *visibility* over-inclusion entry (§6.3) additionally carries `{ "over_included_rows": <int>, "band": <range> }` so the degradation is quantified per affected band. Empty in `strict` mode. |

#### 4.6.1 Source fingerprint

`source.fingerprint` **MUST** be present. It is `{ "algorithm": "sha256", "value": <hex>, "scope": <str> }`, where `scope` is `"input_file"` (digest of the raw input bytes) or `"canonical_geometry"` (digest of the canonicalized primary geometry + attribute payload, for inputs that are not a single stable file). Computing the fingerprint requires reading the full input. This is the cost of reproducibility and is REQUIRED, not optional.

#### 4.6.2 Receipt–recipe agreement invariant

`processing` **MUST** describe what was actually done, and the declarative blocks **MUST** be consistent with it. Specifically: if `substitutions` records that a requested method was replaced, the corresponding `geometric_levels[].method` **MUST** name the method actually used, not the one requested. The receipt and the recipe MUST NOT contradict each other. A file in which they disagree is malformed. This makes the honest-failure principle (§2.6, §8.4) permanent and inspectable.

### 4.7 Scale-range semantics (`applicable_range`) — normative

Every `applicable_range` is `{ "min_scale": <number>, "max_scale": <number> }` with `min_scale < max_scale`, interpreted as scale **denominators** under the convention of §6.1 (**larger denominator = coarser / further out**). All such ranges — in `geometric_levels` (§4.3) and `selection_levels` (§4.4) — are **half-open intervals**:

> An `applicable_range` covers exactly the scales `S` satisfying **`min_scale ≤ S < max_scale`**.

**Shared-boundary rule.** Two adjacent bands are *contiguous* when the finer band's `max_scale` equals the coarser band's `min_scale` (a single shared number). Under the half-open rule that shared number belongs to **exactly one** band — the band for which it is the **`min_scale`** (the **coarser** band, since its denominators start there). The finer band, for which the number is its exclusive `max_scale`, does **not** include it. This makes contiguous bands non-overlapping *by construction*, so the contiguity-and-non-overlap requirements (§5.4, §6.4.1) are satisfiable, and two independent readers route any boundary scale to the same band — the cross-implementation-agreement defect this rule fixes.

> The inclusive edge is the fine (small-denominator) edge and the exclusive edge is the coarse (large-denominator) edge, matching the web-map convention where a `minzoom` threshold is inclusive. This is consistent with Tier-1 stamping `vis_min_scale ≤ S < vis_max_scale` (§6.1), where the fine bound `vis_min_scale` is inclusive and the coarse bound `vis_max_scale` is exclusive.

**Outer edge (normative).** The half-open rule is **uniform** — there is **no** per-band special case (no "closed interval for the last band only"); a single rule plus one sentinel is less error-prone than mixing closed and half-open bands. Consequently the coarsest band's `max_scale` is exclusive, so the **global most-zoomed-out scale would otherwise have no owner**. To prevent the coarsest features from vanishing at full zoom-out, a writer **MUST** set the coarsest band's `max_scale` to a finite **sentinel** strictly greater than any scale denominator that will ever be queried (RECOMMENDED sentinel: `1e12`, far beyond any real map scale). The value **MUST** remain a finite number so Tier-1 numeric range-pruning still works — do **not** use `null` or infinity. A row visible in the coarsest band is therefore stamped with `vis_max_scale` = this sentinel. Symmetrically, the finest band's `min_scale` SHOULD be at or below the smallest denominator ever queried; its *inclusive* lower edge usually makes this a non-issue.

---

## 5. Geometric LOD semantics

### 5.1 Simplify-from-base

Every geometric level **MUST** be derived from the primary geometry column, never from another generalized level. This avoids compounding simplification error. (`source_column` MUST equal `primary_column`.)

### 5.2 Tolerance and CRS interpretation

Simplification **tolerances** (`method_params`) are interpreted in the **`simplification_crs`** — the planar CRS the writer generalized in — which is recorded in the receipt as `processing.simplification_crs` (§4.6). Simplifying in geographic degrees (e.g. EPSG:4326) is geometrically uneven across latitudes; writers **SHOULD** simplify in a planar CRS appropriate to the data extent and **MUST** record the CRS used in `processing.simplification_crs`. The choice of CRS is the writer's; the obligation is to record it.

`canonical_crs` (§4.1) is a *different* field: it is the CRS the output primary geometry, the bbox covering, and `rtree_scale` spatial bounds are written in — not the tolerance CRS. The two are commonly different (e.g. `canonical_crs` = EPSG:4326 for GeoParquet interchange, `simplification_crs` = a national planar CRS for meaningful metre tolerances). Scale **denominators** are dimensionless map-scale ratios (§4.7) and are not themselves expressed in a CRS.

### 5.3 Methods and backends (registry)

A **method** is a named simplification algorithm. A **backend** is an implementation that satisfies the backend contract:

> Given a geometry column and `method_params`, return a geometry column of the same length and row order, each output geometry being a simplification of the corresponding input geometry.

Backends are of two flavors, registered uniformly:

- **In-process** (imported and called directly). Shipped by default. Examples: `douglas_peucker`, `visvalingam` via Shapely/GEOS.
- **Subprocess** (orchestrates an external tool). OPTIONAL; present only if the tool is installed. Examples: `topology_preserving` via mapshaper or GRASS `v.generalize`.

The `method` field is **informational to readers** — output is plain geometry. Readers MUST NOT need to understand a method to use a level. Adding a backend never affects readers.

### 5.4 Scale-range contiguity (geometric)

Across all `geometric_levels`, `applicable_range` values **MUST** be contiguous and non-overlapping over the range they cover, under the half-open interpretation of §4.7 (adjacent bands share one boundary number, which belongs to the coarser band only). Two levels both covering the same scale `S` is malformed: a reader would have no principled basis to choose. Scales not covered by any geometric level fall back to the primary geometry. Writers **MUST** validate contiguity and non-overlap per §4.7.

### 5.5 Reader selection (geometric)

Given a viewport scale denominator `S`, a reader selects the `geometric_levels` entry whose `applicable_range` **contains** `S` — i.e. the entry with `min_scale ≤ S < max_scale` (§4.7). Because ranges are half-open and non-overlapping, at most one entry matches. If none matches, the reader uses `primary_column`.

---

## 6. Semantic LOD (selection) semantics

Selection controls which rows are drawn at a given scale. It is expressed at three capability tiers forming a **strict precedence ladder with mandatory fallback**.

### 6.1 Tier 1 — baked visibility columns (canonical, universal)

A writer **MUST** emit, per the `visibility_columns` declaration, two numeric columns per row: `vis_min_scale` and `vis_max_scale`. A feature is visible at scale `S` iff **`vis_min_scale ≤ S < vis_max_scale`** (half-open, consistent with the `applicable_range` convention of §4.7: the fine bound `vis_min_scale` is inclusive, the coarse bound `vis_max_scale` is exclusive). Per-row stamping from band membership and the contiguity precondition are normative in §6.3.

These columns are the **canonical ground truth** for selection. Any Parquet reader can range-filter two numeric columns and prune by column statistics, with no knowledge of GP-LOD. Tier 1 is the guaranteed floor every reader converges to.

> Scale convention: larger denominator = coarser/further out. A feature visible only when zoomed in close has a small `vis_max_scale`. A motorway visible from far out has a large `vis_max_scale`.

> **Mapping to other ecosystems (informative).** The denominator convention here is the *inverse* of how some tools name their bounds — map columns by meaning, not by name:
> - **Esri / ArcGIS:** `vis_max_scale` (the coarse, large-denominator bound) corresponds to a layer's **`minScale`**; `vis_min_scale` (the fine, small-denominator bound) corresponds to **`maxScale`**. Naming them by field name will silently invert visibility. ArcGIS Pro reads GeoParquet, so this trap is real for Esri integrators.
> - **MVT / web maps:** `vis_min_scale` ↔ `maxzoom` (fine/zoomed-in) and `vis_max_scale` ↔ `minzoom` (coarse/zoomed-out), since zoom and scale denominator are inversely related.

### 6.2 Tiers 2 and 3 — overrides

- **Tier 2 — predicate AST** (§6.4.2): a portable structured predicate. A reader that implements the AST MAY evaluate it for live override (e.g. user toggles "show lanes"). A reader that does not implement it ignores `predicate_ast` and falls back to Tier 1.
- **Tier 3 — SQL** (§6.4.3): a DuckDB-dialect `WHERE` body. A DuckDB-backed reader MAY use it for arbitrary expressiveness. A non-DuckDB reader ignores it and falls back to Tier 2, then Tier 1.

### 6.3 Visibility stamping, per-row contiguity, and the agreement invariant

This section is **normative for readers and writers both** (it was previously stated only in the writer spec; a reader implementing against this document must rely on it).

**Multi-band stamping.** A row may satisfy the predicates of more than one `selection_levels` band. For each row, let `M` be the set of bands whose predicate the row matches. The writer sets:

- `vis_min_scale` = `min` of `min_scale` over the bands in `M`,
- `vis_max_scale` = `max` of `max_scale` over the bands in `M`.

A row matching no band is not visible at any scale (it is given an empty interval, e.g. `vis_min_scale = vis_max_scale`, which the half-open test of §6.1 renders never-visible).

**Per-row contiguity precondition.** Tier 1 represents each row's visibility as a *single* half-open interval `[vis_min_scale, vis_max_scale)`. This is faithful **only if** the bands in `M` are **contiguous** in scale order (an unbroken run under §4.7). If a row matches a non-contiguous set of bands (e.g. visible far out, hidden mid, visible near), no single interval can represent it, and Tier 1 would disagree with Tiers 2/3. A writer **MUST**:

- in `strict` mode: **fail** with an error identifying the affected rows and bands;
- in `best_effort` mode (an explicitly non-strict conformance class, §8.4): write the convex interval `[min, max)` (over-including the gap), record an `over_included_rows` count per affected band in `processing.substitutions`, and accept that for those rows Tier 1 deliberately disagrees with Tiers 2/3.

> Most real selection is monotonic (a feature that appears at coarse scale stays visible when zooming in), so this precondition is naturally satisfied. It exists to keep the universal Tier-1 representation honest where selection is non-monotonic, rather than silently over-including.

**Agreement invariant (row/scale granularity).** `predicate_ast` and `predicate_sql`, when present, **MUST** be semantically equivalent to the authored rule that produced the visibility columns. Equivalently and checkably: for every row and every scale `S`, Tier-1 membership (`vis_min_scale ≤ S < vis_max_scale`) **MUST** equal "`S` lies in some band `B` (per the half-open range of §4.7) whose predicate the row matches." The three tiers are the same intent at three capability levels, not independent truths. A file whose SQL or AST disagrees with its baked columns — at any row/scale — is malformed (except for the `best_effort` over-included rows above, which make the file `best_effort`-conformant only).

**Tier materialization.** Writers materialize all available tiers from one authored rule (§4.4 `authored_in`):

- Author in SQL → execute in DuckDB to stamp visibility columns; store SQL verbatim; best-effort-lower to AST.
- Author in AST → evaluate to stamp columns; store AST; emit equivalent SQL.
- Author in columns → store columns; AST and SQL null.

### 6.4 Predicate forms

#### 6.4.1 Scale-range contiguity (selection)

`selection_levels` ranges **MUST** be contiguous and non-overlapping under the half-open interpretation of §4.7, independently of `geometric_levels` ranges. The two axes need not share boundaries. Writers MUST validate.

#### 6.4.2 Predicate AST grammar

The AST is a JSON tree. Nodes:

```
Logical:    { "op": "and" | "or", "args": [ <node>, ... ] }
            { "op": "not", "arg": <node> }
Membership: { "op": "in" | "not_in", "column": <str>, "values": [ <scalar>, ... ] }
Comparison: { "op": "eq"|"ne"|"lt"|"le"|"gt"|"ge", "column": <str>, "value": <scalar> }
Null:       { "op": "is_null" | "not_null", "column": <str> }
Constant:   { "op": "true" } | { "op": "false" }
```

Columns referenced MUST exist. The grammar is deliberately limited: no joins, no computed expressions. Anything outside it sets `predicate_ast` to null (§6.5).

#### 6.4.3 SQL form

`predicate_sql` is the body of a `WHERE` clause in DuckDB SQL dialect, referencing columns of the file. It MAY use any DuckDB-expressible logic. Readers without a compatible engine MUST NOT attempt to parse it and MUST fall back.

### 6.5 Best-effort AST lowering

Arbitrary SQL does not always reduce to the AST grammar (subqueries, functions). Writer behavior:

1. Always stamp Tier-1 columns by executing the authored rule.
2. Always store the authored form verbatim.
3. Produce the AST **only** when the predicate is within the grammar. Otherwise `predicate_ast` is null; Tier 3 and Tier 1 carry it.

No correctness is lost; capability reduces gracefully. The recommended pattern for selection logic beyond the AST grammar is to **precompute a boolean column** and reference it, keeping the runtime predicate trivial.

### 6.6 Reader selection (semantic)

Given scale `S`, a reader picks the `selection_levels` entry whose range **contains** `S` (`min_scale ≤ S < max_scale`, §4.7), then applies the **highest tier it supports**:

```
Tier 3 (SQL, if reader is DuckDB-backed and predicate_sql present)
   ↓ else
Tier 2 (AST, if reader implements AST and predicate_ast present)
   ↓ else
Tier 1 (vis_min_scale <= S < vis_max_scale)   ← always available
```

A Core reader always lands on Tier 1 and produces a correct result.

---

## 7. Embedded spatial index

### 7.1 Rationale

An optional index enables row/page pruning beyond what row-group bbox statistics provide. It is stored in bytes the Parquet footer does not reference, so unaware readers never touch it. (Mechanism per OGC GeoParquet issue #279.)

> **Stability disclaimer.** The *embedding mechanism* — placing index bytes in footer-unreferenced regions of the file — tracks an in-progress OGC GeoParquet discussion (#279) that is **not yet ratified**, and the community is weighing more than one strategy (a between-row-groups blob vs. a Parquet-native / user-defined index extension point). This framing may change before it stabilizes. GP-LOD commits to **re-homing the `GPLD` payload and `kind` registry under whichever embedding mechanism the community ratifies**, keeping the payload formats stable across the move. Because the index is OPTIONAL and unaware readers never read these bytes (§3, §7.5), the blast radius of a future change is contained. See §11.

### 7.2 Placement and framing (offset-from-footer)

A Parquet file ends with: `[FileMetaData (footer)] [footer_length: int32 LE] [magic "PAR1"]`.

Index blobs are placed **before the footer**. Each `indexes[]` descriptor records `footer_offset` = the number of bytes from the **start of the footer**, measured **backward**, to the **start of that blob**, and `length` = the blob's total byte length.

A reader locates a blob by:

```
file_size              = total file length
footer_len             = int32 at (file_size - 8)
footer_start           = file_size - 8 - footer_len
blob_start             = footer_start - footer_offset
blob_bytes             = file[blob_start : blob_start + length]
```

Offset-from-footer is chosen for **rewrite survival**: a utility may strip the footer, append/replace an index, and rewrite the footer, with blob positions expressed relative to the footer rather than as absolute offsets.

### 7.3 Blob header (self-identifying)

Every index blob **MUST** begin with this fixed header so it is identifiable even if separated from the manifest:

| Bytes | Field | Value |
|---|---|---|
| 0–3 | magic | ASCII `GPLD` (0x47 0x50 0x4C 0x44) |
| 4–5 | header_version | uint16 LE, currently 1 |
| 6–7 | kind_code | uint16 LE (§7.4) |
| 8–15 | payload_length | uint64 LE, byte length of payload following the header |
| 16+ | payload | kind-specific |

The manifest `kind` string and the blob `kind_code` MUST agree. Readers MAY validate the magic and reject blobs that do not begin with `GPLD`.

### 7.4 Index kind registry

| `kind` string | `kind_code` | Description |
|---|---|---|
| `none` | 0 | No index; ordering only. (Descriptor normally omitted.) |
| `hilbert_rtree` | 1 | **Default.** Packed Hilbert R-tree over features/pages; static, built once from Hilbert leaf order. Best general rectangle index. |
| `rtree_scale` | 2 | Scale-fused R-tree. Each entry is a box in (x, y) plus a half-open span in scale `[min_scale, max_scale)` (§4.7). One descent answers "in rectangle R and visible at scale S", fusing spatial and semantic pruning. |
| `kdtree` | 3 | k-d tree. For point-dominant data and nearest-neighbor. |
| `grid` | 4 | Uniform grid bucket map. |
| `quadtree` | 5 | Adaptive quadtree bucket map; for non-uniform density. |
| `hilbert_range` | 6 | Per-page `[min_hilbert, max_hilbert]` + page bbox. Featherweight; range lookups on the curve value. |

`kind_code` values 0–6 are reserved as above. Implementations defining new kinds MUST use a `kind` string and SHOULD coordinate a `kind_code` to avoid collision. Unknown `kind` → fallback (§7.5).

Like `method` (§5.3), an index `kind` may have multiple **engines** (implementations), selected per index via `engine` and recorded in the descriptor; an engine whose library is unavailable is handled by the §8.4 capability model (strict fails loud, best-effort omits). The reference writer builds `rtree_scale` (the scale-fused payload below, read by the browser reader), `hilbert_rtree` and `kdtree` (the `geo-index` crate's flatbush byte layout), and `grid`; `quadtree` and `hilbert_range` are reserved kind codes with no builder yet. A kind whose serialized layout is not `rtree_scale`'s is self-identifying via its `kind_code`, so adding one never affects an unaware reader.

#### 7.4.2 DGGS cell-id columns (optional)

A writer **MAY** also emit **discrete global grid** cell ids — **S2**, **H3**, or **Geohash** — as plain `UINT64` columns (`cell_columns` in the recipe), one cell per feature at a chosen resolution. These are ordinary columns an unaware reader ignores (like generalized geometry columns, §5.1); they are recorded under `geo_lod.dggs` as `{column, system, resolution, engine}`. They enable cell-range queries, exact hierarchical roll-up (S2), and hex aggregation/joins (H3) by reader/engines that understand them, and may also be used as the ordering `curve`. The cell id is **canonical** for its system, so the choice of encoder engine (e.g. `h3o` vs `h3-py`) is a pure performance/packaging decision and never changes a column's values.

### 7.4.1 `rtree_scale` payload (normative)

**Motivation.** Dual-pushdown (bbox row-group pruning + Tier-1 visibility range filter) prunes space and scale as two *independent* filters: a spatially-surviving row group still has every feature's visibility scanned, so a spatially-compact but scale-irrelevant region (e.g. a dense city at far zoom) is fetched and scanned only to be discarded. `rtree_scale` makes space and scale prune *together* — a subtree that is spatially relevant but scale-irrelevant (or vice versa) is never descended. This compounding is what earns the index at earth scale, where the non-compounded scan dominates cost.

**Structure.** A static, packed, bottom-up R-tree over **3D boxes**. Each leaf occupies a box in (x, y) and an interval in scale: `(minx, miny, maxx, maxy, min_scale, max_scale)`. Spatial bounds are in the file's **`canonical_crs`** (the output CRS, §4.1) and **MUST** equal the bbox covering column for that row (§7.6) — they are therefore in the *same* CRS as the covering, never in `simplification_crs`. The scale interval **MUST** equal the row's `vis_min_scale`/`vis_max_scale` (§7.6) and is interpreted under the half-open convention of §4.7. Leaves are in the same order as the rows (Hilbert order per §4.2), so leaf index = row position and the index doubles as a row locator. Internal nodes union all six bounds of their children: spatial bounds union as bounding boxes; scale bounds union as the half-open `[min(child min_scale), max(child max_scale))`.

**Query semantics.** For viewport rectangle `(qminx, qminy, qmaxx, qmaxy)` at scale `S`, descend from the root (§ "Tree navigation" below for how children are located); visit a node iff **both**:
- spatial overlap: `not (maxx < qminx or minx > qmaxx or maxy < qminy or miny > qmaxy)`, **and**
- scale containment: `min_scale ≤ S < max_scale` (half-open, matching Tier-1 §6.1 and the leaf scale interval).

A node failing either test is pruned with its entire subtree. Leaves passing both at the leaf level give the row positions to fetch. (The half-open scale test is conservative at internal nodes: a node is descended iff some leaf below it could match, because an internal node's scale interval is the union `[min child min_scale, max child max_scale)`.)

**Byte layout.** After the 16-byte `GPLD` header (`kind_code = 2`), the payload is:

```
Header block (24 bytes):
  uint64  num_items      // leaf count = row count
  uint32  node_size      // children per node (e.g. 16)
  uint32  num_levels     // tree levels; leaves = level 0
  uint32  coord_type     // 0 = float64 (default), 1 = float32   (spatial coords)
  uint32  scale_type     // 0 = float64 (default), 1 = float32   (scale values)

Per level, bottom-up (level 0 first = leaves):
  uint64  count          // nodes at this level
  count × node record:
    spatial: 4 × coord_type   // minx, miny, maxx, maxy
    scale:   2 × scale_type   // min_scale, max_scale
```

All scalar fields — integers and IEEE-754 floats alike — are **little-endian**. Within each node record the six values **MUST** appear in exactly this order (normative): `minx, miny, maxx, maxy` (spatial, `coord_type`) then `min_scale, max_scale` (scale, `scale_type`). Writer and reader therefore agree on field *positions*, not merely on the record's byte total. `coord_type`/`scale_type` are declared per file. **The default for both is float64** (full precision; the index remains usable for analysis, not display-fetching only). **float32 is an OPTIONAL size optimization** for earth-scale files where coordinates need only display precision; a file electing float32 sets the corresponding type field, and a reader **MUST** honor the declared types.

Node record size = `4 × sizeof(coord_type) + 2 × sizeof(scale_type)`: 48 bytes with float64 throughout (default), 24 bytes with float32 throughout. For N leaves and node_size B, total nodes ≈ N·B/(B−1); at B=16 the index overhead is ≈ 6.7% over the leaf array (the leaf array is N records and the internal nodes add ≈ N/(B−1) ≈ N/15 ≈ 6.7%·N more).

**Tree navigation (normative).** The node arrays alone are not navigable without a stated parent→child rule; this subsection supplies it so an independent implementation can descend and validate the tree. The tree is **positionally packed**, FlatGeobuf-style — there are **no child pointers in the node record**:

- Nodes within each level are stored **in Hilbert leaf order**. Level 0 is the leaves, in row order (leaf index = row position). Level `L` is built bottom-up over level `L−1`.
- **Level sizes** are derived: `count(0) = num_items`; `count(L) = ceil(count(L−1) / node_size)`. The top level has `count = 1` (the root); `num_levels` is the number of levels. Each level's serialized `count` field (byte layout above) **MUST** equal this derivation; a reader MAY use it to validate.
- **Child-mapping rule.** The children of the internal node at index `i` on level `L` (for `L ≥ 1`) are the contiguous run of nodes on level `L−1` at indices `[i × node_size, min((i+1) × node_size, count(L−1)))`. The final node of a level may therefore have **fewer than `node_size`** children (a short node); all earlier nodes are full. This is the inverse of the bottom-up packing the builder performs.
- **Locating a level's byte offset.** Levels are serialized bottom-up (level 0 first). A reader parses sequentially: at each level it reads the `uint64 count`, then `count` node records of `node_record_size` bytes, recording that level's start offset before advancing. After all `num_levels` levels are parsed, the single node of the last level is the root. (Equivalently, level `L`'s start = payload start + 24-byte header block + Σ over `k < L` of `8 + count(k) × node_record_size`.)
- **Descent.** Begin at the root (the sole node of the top level). For each surviving node at level `L ≥ 1`, recurse into its child run on level `L−1` per the rule above; at level 0 a surviving node's index is the row position to fetch.

**Descriptor.** The `indexes[]` entry for an `rtree_scale` records its build parameters:

```json
{
  "kind": "rtree_scale",
  "footer_offset": 268435456,
  "length": 268435456,
  "params": {
    "node_size": 16,
    "coord_type": "float64",
    "scale_type": "float64",
    "scale_convention": "denominator"
  }
}
```

`scale_convention` (`"denominator"`: larger = coarser, per §6.1; intervals half-open per §4.7) is recorded so readers interpret the interval correctly.

**Scale / partitioning.** At earth scale a single monolithic `rtree_scale` may be multi-GB; such datasets are **sharded across files**, each file carrying its own per-file `rtree_scale` over its own subtree. The format permits this because files are independent (§7.7, multiple-file collections). **Cross-file routing — directing a query to the correct shard — is out of scope for this format and is the responsibility of a catalog layer above it (e.g. STAC).** The format describes a file; the catalog describes a collection.

**Fallback.** A reader that does not implement `rtree_scale` falls back per §7.5 to bbox-stat pruning + Tier-1 visibility range filter — i.e. exactly dual-pushdown, producing the correct result without the compounded pruning. `rtree_scale` is therefore a strict performance addition that never splits the ecosystem: the floor is always dual-pushdown.

### 7.5 Reader fallback ladder (index)

```
Best index kind the reader implements (richest pruning)
   ↓ else
Row-group bbox statistics pruning (always available in valid GeoParquet)
   ↓ else
Full scan of surviving row groups
```

A reader encountering an unknown `kind` MUST ignore that descriptor and fall back, never error.

### 7.6 Agreement invariant (index)

An index is an accelerator, never a competing truth. Its contents **MUST** be consistent with the actual row order, geometry, and — for `rtree_scale` — the visibility columns. An `rtree_scale` whose scale spans disagree with `vis_min_scale`/`vis_max_scale` is malformed.

### 7.7 Multiple indexes

A file MAY carry multiple index blobs (e.g. a universal `hilbert_rtree` plus an advanced `rtree_scale`). Each is a separate `indexes[]` descriptor and a separate blob before the footer. A reader uses the richest kind it understands.

---

## 8. Writer obligations

A conformant Core writer **MUST**:

1. Produce a valid GeoParquet file with a full-resolution, standard-encoded primary geometry column and a valid `geo` key.
2. Emit a valid `geo_lod` key (§4).
3. Apply spatial ordering (default Hilbert; §4.2) sorting non-point geometries by the declared `sort_point`.
4. Provide **per-row spatial bounds** usable for pruning on the primary geometry, in `canonical_crs`: a GeoParquet 1.1 **bbox covering column** (RECOMMENDED, and REQUIRED whenever an `rtree_scale` index is built, since its leaf boxes MUST equal this column, §7.4.1/§7.6), **or**, on the GeoParquet 2.0 native-geometry path where per-chunk native statistics exist, those native statistics MAY satisfy row-group pruning — but a per-row box is still REQUIRED as the substrate for any `rtree_scale`. (Raw WKB yields no useful column statistics on its own, which is why the covering column exists.)
5. Size row groups per `row_group_rows` (default within 50,000–150,000) so statistics enable pruning. (Note: a single-row-group file defeats all pruning.)
6. For each `selection_levels` entry, stamp Tier-1 `vis_min_scale`/`vis_max_scale` columns by executing the authored rule (multi-band stamping and the per-row contiguity precondition per §6.3), and store derived AST/SQL per §6.3 / §6.5.
7. Validate scale-range contiguity and non-overlap for `geometric_levels` (§5.4) and `selection_levels` (§6.4.1), independently, under the half-open convention of §4.7.
8. Emit the `processing` provenance object (§4.6), including a source fingerprint (§4.6.1). Computing the fingerprint requires reading the full input.
9. Guarantee the agreement invariants (§6.3, §7.6, §4.6.2).

A writer **MAY**: produce geometric levels, build one or more index blobs.

### 8.4 Missing-backend behavior — fail loud by default; `strict` vs `best_effort` conformance

`mode` (§4.6) selects between two **conformance classes**:

- **`strict` (default, fail-loud).** If a requested simplification backend or index builder is unavailable (e.g. `topology_preserving` requested but no external tool installed), or any row would require a non-contiguous visibility interval (§6.3), the writer **MUST fail with a clear error** identifying the missing capability or the affected rows. A `strict` file satisfies every agreement invariant exactly; `substitutions` is empty.
- **`best_effort` (opt-in, non-strict).** The writer **MAY** substitute the nearest available capability and/or write the convex visibility interval for non-contiguous rows (§6.3), but **MUST NOT** substitute silently: every substitution is recorded in `processing.substitutions` (with an `over_included_rows` count for the visibility case), and any change to a declared `method`/`kind` is reflected in the declarative metadata so the receipt and recipe agree (§4.6.2). A `best_effort` file is **conformant only as `best_effort`**: for over-included rows, Tier 1 deliberately disagrees with Tiers 2/3, and a consumer requiring exact Tier-1↔Tier-2/3 agreement MUST treat such a file accordingly. The `mode` field makes the class self-describing.

Silently delivering Douglas-Peucker when topology-preserving was requested, or silently over-including visibility, is non-conformant in either class.

---

## 9. Reader obligations

### 9.1 The shared-rows invariant

All LOD levels (geometric and semantic) operate over the same rows in the same order. Generalized geometry columns are aligned 1:1 with the primary column and with attribute columns. A reader relies on this: selecting a geometric level is choosing a column; selecting features is choosing rows; attributes are read from the same row regardless of geometric level.

### 9.2 Render loop (informative)

Given viewport rectangle `R` and scale `S`:

1. Determine candidate row groups/pages via the best index (§7.5) or bbox stats, intersecting `R`.
2. Select the geometric level column for `S` (§5.5).
3. Apply selection at the highest supported tier for `S` (§6.6).
4. Read only the chosen geometry column + needed attribute columns, only for surviving rows.
5. Decode and render.

> **HTTP round-trip strategy (informative).** Parquet's access pattern is footer-first, then per surviving (row group × column) a byte-range read. Naively this is heavier on round-trips than a format like FlatGeobuf (whose cold path is header + index descent then one contiguous feature-range read), even though GP-LOD usually moves *fewer bytes* thanks to columnar projection (only the chosen geometry-level column + needed attributes). The trade is bytes-saved vs. round-trips-spent; readers SHOULD minimize the round-trips by: (a) issuing a **single combined tail GET** sized to capture the footer *and* the embedded `GPLD` index in one request — the offset-from-footer framing (§7.2) makes the index location computable from the footer-length field, so a tail of a few hundred KB typically captures both; and (b) **coalescing adjacent column-chunk byte ranges** for surviving row groups into one request rather than one GET per chunk. Tight Hilbert ordering and row-group sizing (§4.2, §8) keep surviving row groups few and their column chunks contiguous, which is what makes coalescing effective.

### 9.3 Mandatory graceful fallback

A reader opening a file with no `geo_lod` key, or lacking support for declared methods/kinds/tiers, **MUST** degrade — to the primary geometry, to Tier-1 selection, to bbox pruning — and produce a correct result. No declared-but-unsupported extension may cause an error.

---

## 10. Worked example (SUMO network, EPSG:4326)

Input: `winterthur.geoparquet` — a SUMO road network, 56,020 LineString features in one row group, EPSG:4326, no bbox covering. Columns include `type`, `element`, `priority`, `num_lanes`. `type` values range from `highway.motorway` (68 rows) and `highway.primary` (685) down to `lane2lane` (21,029) and `edge2edge` (18,496) connection geometry.

The visualization problem is **not** geometric size — no single edge is large. It is feature *count and relevance*: at city scale, 39k+ connection lines must not be drawn. This is handled by the **selection** axis; geometric simplification is secondary here.

A GP-LOD writer would:

1. Reproject a working copy to a planar CRS (e.g. EPSG:2056, CH1903+/LV95) for meaningful tolerances; record it as `processing.simplification_crs`. Write the output primary geometry in `canonical_crs` = EPSG:4326 (GeoParquet default); the bbox covering and any `rtree_scale` bounds are in that same `canonical_crs`.
2. Hilbert-sort by edge centroid; rewrite into ~75k-row groups (here, one group, so pruning gains come once the data grows or is partitioned).
3. Add a bbox covering column (in `canonical_crs`).
4. Author three `selection_levels` in SQL. Ranges are **half-open** (§4.7): each covers `min_scale ≤ S < max_scale`, adjacent bands share one boundary number that belongs to the coarser band, so they are contiguous and non-overlapping:

```
Band A  [100000, 1e12)   WHERE type IN ('highway.motorway','highway.trunk',
                                          'highway.primary')
                          -- coarsest band; max_scale is a sentinel above any
                          -- queried scale so motorways stay visible fully zoomed out (§4.7)
Band B  [10000, 100000)  WHERE element IN ('edge','node')
                          AND type NOT IN ('right_before_left','priority')
Band C  [1, 10000)       WHERE TRUE     -- everything, incl. lanes & connections
```

   Boundary `S = 100000` belongs to Band A (its `min_scale`), `S = 10000` belongs to Band B — never to two bands at once. The writer executes each in DuckDB to stamp `vis_min_scale`/`vis_max_scale` (using the multi-band rule of §6.3), stores the SQL, and lowers each to the AST (all three are within the grammar).

5. Optionally add geometric levels (Douglas-Peucker or Visvalingam via Shapely) for the long highway lines at coarse bands.
6. Optionally build a `hilbert_rtree` and, for benchmarking the fused query, an `rtree_scale`.

Result: a file a vanilla GeoParquet reader opens as 56,020 full-resolution LineStrings; a Core GP-LOD reader draws only motorways at city scale via Tier-1 range filter; an Extended reader can live-toggle "show connections" via the AST or SQL, and prune space+scale in one descent via `rtree_scale`.

---

## 11. Open questions before stabilization

- Exact `method_params` schemas per shipped backend (tolerance units, topology options).
- Canonical scale-denominator ↔ Web-Mercator-zoom table for `zoom_hint` derivation.
- A cross-file sharding/routing convention for earth-scale `rtree_scale` collections is intentionally **out of scope** for this format (§7.4.1) and is expected to be defined by a catalog layer (e.g. STAC). Listed here to mark the boundary, not as an open item within the format.
- Coordination with OGC GeoParquet issue #279 on a shared index framing. Two **embedding mechanisms** are currently in contention upstream (a between-row-groups blob vs. a Parquet-native / user-defined index extension point); the embedding is not yet ratified (§7.1). GP-LOD will re-home the `GPLD` payload and `kind` registry under whichever the community ratifies, so `hilbert_rtree`/`rtree_scale` converge to the community format under the same `kind`.
- **GeoParquet 2.0 native-statistics interaction.** On the 2.0 native-geometry path, per-chunk native statistics exist and the planned direction is to drop the 1.1 covering column. GP-LOD still requires a **per-row** spatial box as the substrate for `rtree_scale` (native stats are per-chunk), so the relationship between the covering column, native stats, and the index substrate on the 2.0 path needs a normative pass (§8 item 4 takes the conservative position for now).
- **Transactional / mutable row groups (future work).** GP-LOD 0.1 is write-once / read-mostly: any edit forces a full rewrite (re-order, re-stamp, rebuild index, re-fingerprint). A future revision may define a convention for updating row groups in place (and the receipt/fingerprint semantics that implies) so the format can serve higher-churn workloads. Out of scope for 0.1; recorded here to mark the intended direction.

---

*End of draft 0.1.1.*
