# GeoParquet-LOD Writer Specification

**Version:** 0.1.1-draft
**Companion to:** GeoParquet-LOD Specification 0.1.1-draft (the "format spec")
**Status:** Draft for review. Defines the behavior a conformant GP-LOD writer MUST implement. Implementation-language-agnostic.

> **Changelog 0.1.0-draft → 0.1.1-draft.** Aligned with format-spec 0.1.1: scale ranges are **half-open** `[min_scale, max_scale)` (format §4.7), reflected in Tier-1 stamping (W6.1/W6.3) and validation (W11); the per-row contiguity rule now lives normatively in format §6.3 (W6.3 references it); `rtree_scale` build must produce the positional packing the format's tree-navigation rule requires (W7.2); the bbox-covering obligation is relaxed to "covering column OR 2.0 native statistics" (W4.4); W11's by-construction vs. verified-by-reread split downgrades selection agreement to an instance-level mask check; `best_effort` is an explicit non-strict conformance class (W8) recording `over_included_rows`.

The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT", "SHOULD", "SHOULD NOT", "RECOMMENDED", "MAY", and "OPTIONAL" are to be interpreted as described in RFC 2119.

This document specifies *what the writer does and guarantees*. It does not prescribe code. Every behavioral requirement here maps to a section of the format spec; section references in parentheses (e.g. §6.1) point to the format spec unless prefixed with "W" (this document).

---

## W1. Purpose

A GP-LOD writer **promotes** an ordinary GeoParquet file (or any vector source a geospatial reader can load) into a GeoParquet-LOD file: a strict GeoParquet superset in which multi-scale rendering decisions are **baked at write time** so that a frontend renders by metadata-driven partial reads alone, with no client-side simplification or query evaluation.

The writer is the component that does the expensive, opinionated work once. The two LOD axes (§1):

- **Semantic LOD (selection):** the writer *executes* per-band selection queries and stamps the result into per-row visibility columns.
- **Geometric LOD:** the writer *generalizes* geometry into additional columns, one per scale band.

Plus the supporting structure that makes partial reads work: spatial ordering, row-group sizing, a bbox covering column, an optional embedded index, and a processing receipt.

---

## W2. Inputs

### W2.1 Source data

A writer **MUST** accept a valid GeoParquet file as input. A writer **SHOULD** accept any vector source loadable by a common geospatial stack (Shapefile, GeoJSON, GeoPackage, FlatGeobuf, PostGIS query result). The source provides: a geometry column, an attribute table, and a source CRS.

### W2.2 LOD configuration

The writer is driven by a **configuration object** describing the intended LOD. It **MUST** be expressible as an in-memory structure (e.g. a dictionary) and **SHOULD** be loadable from a JSON or YAML file with identical semantics. The configuration has the following shape:

```yaml
output:
  primary_column: geometry        # name of the full-resolution geometry column in output
  canonical_crs: EPSG:4326        # CRS the output's primary geometry is written in (GeoParquet default 4326)
  simplification_crs: EPSG:2056   # planar CRS in which simplification tolerances are interpreted (W5.2)
  row_group_rows: 75000           # target row-group size (W4.3)
  bbox_column: bbox               # name of the GeoParquet 1.1 covering column (W4.4)

ordering:
  curve: hilbert                  # hilbert | z | geohash | none   (W4.2)
  sort_point: centroid            # centroid | first_vertex | bbox_min

selection_bands:                  # ordered list; semantic LOD (W6)
  - range: { min_scale: 100000, max_scale: 1000000 }
    authored_in: sql              # sql | ast | columns
    sql: "type IN ('highway.motorway','highway.trunk','highway.primary')"
  - range: { min_scale: 10000, max_scale: 100000 }
    authored_in: ast
    ast: { op: in, column: element, values: [edge, node] }
  - range: { min_scale: 1, max_scale: 10000 }
    authored_in: sql
    sql: "TRUE"

geometric_levels:                 # optional list; geometric LOD (W5)
  - column: geometry_s40
    range: { min_scale: 100000, max_scale: 1000000 }
    method: visvalingam           # open identifier (W5.3)
    method_params: { tolerance: 40.0, unit: crs_units }
    backend: shapely              # optional; writer picks default if omitted
  - column: geometry_s10
    range: { min_scale: 10000, max_scale: 100000 }
    method: douglas_peucker
    method_params: { tolerance: 10.0, unit: crs_units }

indexes:                          # optional list; embedded indexes (W7)
  - kind: hilbert_rtree
    params: { node_size: 16 }

mode: strict                      # strict | best_effort   (W8)
fingerprint: { algorithm: sha256, scope: input_file }   # W9
```

A writer **MUST** validate the configuration before processing and reject (with a clear error) any configuration that violates the constraints in W4–W9 — in particular scale-range contiguity (W5.4, W6.4) and the existence of referenced attribute columns.

> All `range` / `applicable_range` values are **half-open** `[min_scale, max_scale)` (format §4.7): adjacent bands share one boundary number, which belongs to the coarser band (the one for which it is `min_scale`). Bands that touch at a boundary (e.g. `max_scale: 100000` and `min_scale: 100000` above) are therefore contiguous and non-overlapping — *not* an overlap error. The coarsest band's `max_scale` SHOULD be a sentinel above any scale that will be queried, so its features stay visible fully zoomed out (format §4.7).

---

## W3. Pipeline (normative order)

A writer **MUST** perform these stages. Stages that only produce optional artifacts (geometric levels, indexes) are skipped when not configured, but the ordering of the stages that do run **MUST** be preserved, because later stages depend on earlier ones (ordering must precede row-group assignment; selection execution must precede visibility-column stamping; everything must precede metadata emission).

1. **Load** source; record `input_rows`, `input_crs`, source format (W2.1, feeds W9 receipt).
2. **Fingerprint** the source (W9). This requires reading the full input.
3. **Reproject** a working copy to `simplification_crs` for geometric operations; the output's primary geometry is written in `canonical_crs` (W5.2).
4. **Order** rows by the configured curve and sort point (W4.2).
5. **Assign row groups** at the configured size (W4.3).
6. **Compute** the bbox covering column on the primary geometry (W4.4).
7. **Execute selection** per band; **stamp** `vis_min_scale`/`vis_max_scale` (W6); derive AST/SQL counterparts (W6.5).
8. **Generalize** geometry per geometric level, if configured (W5).
9. **Assemble** the output table: primary geometry, attributes, bbox column, visibility columns, generalized geometry columns.
10. **Write** the Parquet file with per-column compression (W4.5).
11. **Build and embed** index blob(s), if configured (W7).
12. **Emit** the `geo` and `geo_lod` metadata, including the processing receipt (W10).
13. **Validate** all agreement invariants on the finished file (W11).

---

## W4. Structural obligations

### W4.1 GeoParquet superset

The output **MUST** be a valid GeoParquet file (1.1 or 2.0) with a valid `geo` key and a full-resolution, standard-encoded (WKB or native) `primary_column`. An unaware GeoParquet reader **MUST** be able to read the output and obtain the correct full-resolution dataset using only the `geo` key and the primary column (§3).

### W4.2 Spatial ordering

The writer **MUST** order output rows by the configured `curve`. Default is `hilbert`. Non-point geometries are reduced to a representative point per the configured `sort_point` (default `centroid`) for the purpose of computing the ordering key. The ordering is transparent to correctness; it exists to make row-group bbox statistics tight so that pruning is effective (§4.2). The writer **MUST** record the curve and sort point actually used in the receipt (W10).

For `curve: none`, the writer preserves input order and records `none`; pruning quality then depends entirely on the input's existing spatial locality.

### W4.3 Row-group sizing

The writer **MUST** write multiple row groups for inputs large enough to exceed one group, targeting `row_group_rows` (RECOMMENDED 50,000–150,000). The writer **MUST** record the realized row-group count and per-group row counts in the receipt. A single-row-group output defeats all row-group pruning; the writer **SHOULD** warn when the input is large but produces one group due to misconfiguration.

### W4.4 Bbox covering column

The writer **MUST** provide per-row spatial bounds usable for bbox pruning over the primary geometry, in `canonical_crs`. On the GeoParquet 1.1 / WKB path this **MUST** be a bbox covering column (a struct of `xmin,ymin,xmax,ymax`) declared in the `geo` key's `covering` metadata for the primary column — raw WKB yields no useful column statistics on its own, so the covering column is what lets generic Parquet engines prune by bounding box. On the GeoParquet 2.0 native-geometry path, the engine's per-chunk native statistics MAY satisfy row-group pruning and the covering column becomes OPTIONAL — **except** that building an `rtree_scale` (W7.2) requires a **per-row** box (native stats are per-chunk), so a covering column (or equivalent per-row bounds) **MUST** be present whenever an `rtree_scale` is emitted, and its values are what the index leaves equal (§7.6). RECOMMENDED: emit the covering column on both paths for maximum reader compatibility.

### W4.5 Compression

The writer **MUST** apply per-column compression (RECOMMENDED ZSTD). Compression is intrinsic and columnar; this is what keeps the output competitive in size with compressed vector formats while remaining randomly accessible per column chunk.

---

## W5. Geometric LOD obligations

### W5.1 Simplify-from-base

Each generalized geometry column **MUST** be derived from the primary geometry (§5.1), never from another generalized column, to avoid compounding error. The writer records `source_column` = `primary_column` for every level.

### W5.2 CRS for simplification

Simplification **tolerances** (`method_params`) are interpreted in `simplification_crs`, which **SHOULD** be a planar CRS appropriate to the data extent (simplifying in geographic degrees is geometrically uneven). Scale **denominators** are dimensionless map-scale ratios and are **not** expressed in any CRS (format §5.2/§4.7). The writer performs generalization on the reprojected working copy and **MUST** record `simplification_crs` in the receipt. The output's primary geometry is written back in `canonical_crs`; generalized columns MAY be written in `canonical_crs` or `simplification_crs` provided the choice is recorded (RECOMMENDED: write all geometry columns in `canonical_crs` for reader simplicity).

### W5.3 Method/backend dispatch

A **method** is a named generalization algorithm; a **backend** is an implementation satisfying the contract: *given a geometry column and params, return a same-length, same-order geometry column of simplifications.* The writer maintains a **backend registry** with two flavors:

- **In-process backends.** These **MUST** ship by default. A method **MAY** have more than one engine (implementation); the recipe selects one with `method_params.engine`, else the writer uses the method's default, and records the engine actually used (W10). Each engine delegates to a tested reference implementation rather than a bespoke port. The reference writer ships: `douglas_peucker` (engines: `geos` = shapely/GEOS · `psimpl` = vendored psimpl C++ · `rust` = the `geo` crate); `visvalingam` / `visvalingam_whyatt` (`simplification` rust-`geo` wheel · `rust` = the `geo` crate); `reumann_witkam`, `opheim`, `lang` (`psimpl` C++); and `zhao_saalfeld` (a clean-room sleeve-fitting implementation, as no permissive tested one exists in any ecosystem). Native engines are optional compiled extensions (C++ via pybind11, Rust via pyo3); an engine whose library is unavailable at runtime is simply unregistered and handled as a missing capability (§8.4), not silently substituted.
- **Subprocess backends** (e.g. `topology_preserving` via an external tool such as mapshaper or GRASS). These are OPTIONAL and present only when the external tool is available.

The writer **MUST** record, per built level, the method, the backend identifier and version, the tolerance in CRS units, and the before/after average vertex counts (W10). Adding a backend MUST NOT require changes outside the registry, and MUST NOT affect any reader (the `method` field is informational to readers — output is plain geometry).

### W5.4 Scale-range contiguity (geometric)

Across `geometric_levels`, `range` values **MUST** be contiguous and non-overlapping over the range they cover, under the half-open interpretation of format §4.7 (touching at a boundary number is contiguous, not overlapping; the boundary belongs to the coarser band). The writer **MUST** reject configurations where two levels genuinely overlap (a band's half-open interval intersecting another's). Scales not covered by any level fall back to the primary geometry at read time (§5.4, §5.5).

---

## W6. Semantic LOD (selection) obligations

### W6.1 The three-tier ladder

For each selection band the writer produces up to three representations of one authored rule, forming the precedence ladder (§6):

- **Tier 1 — baked visibility columns (canonical, MUST):** two numeric columns `vis_min_scale`, `vis_max_scale`. A feature is visible at scale `S` iff `vis_min_scale ≤ S < vis_max_scale` (half-open, format §4.7/§6.1). Every Parquet reader can range-filter these; this is the universal floor.
- **Tier 2 — predicate AST (MAY):** the portable structured predicate (§6.4.2), for readers that evaluate it as a live override.
- **Tier 3 — SQL (MAY):** the DuckDB-dialect `WHERE` body (§6.4.3), for engine-backed readers.

### W6.2 Authoring and derivation

The user authors each band in one form (`authored_in`). The writer derives the others as far as possible (§6.3, §6.5):

- **authored_in: sql** → the writer **executes** the SQL (via DuckDB) over the attribute table to obtain the per-row match mask; stores the SQL verbatim; **MAY** lower to AST when the predicate is within the AST grammar, else AST is null.
- **authored_in: ast** → the writer **evaluates** the AST to obtain the match mask; stores the AST; **MUST** emit an equivalent SQL string.
- **authored_in: columns** → the user supplies visibility directly; AST and SQL are null.

### W6.3 Visibility stamping and the interval constraint

The multi-band stamping rule, the per-row contiguity precondition, and the row/scale-granularity agreement invariant are **normative in format §6.3** (they bind reader implementers too); the writer obligations here implement them. For each row, the writer determines the set of bands `M` whose predicate the row satisfies, and sets:

- `vis_min_scale` = minimum `min_scale` over the bands in `M`,
- `vis_max_scale` = maximum `max_scale` over the bands in `M`.

Because Tier 1 is a single half-open interval `[vis_min_scale, vis_max_scale)` per row, a row's matched bands **MUST be contiguous** (an unbroken run in scale order, format §4.7). If any row matches a non-contiguous set of bands (visible far, hidden mid, visible near), a single interval cannot represent it faithfully and Tier 1 would disagree with Tiers 2/3, violating the agreement invariant (format §6.3). The writer **MUST**:

- in `strict` mode: **fail** with an error identifying the affected rows/bands;
- in `best_effort` mode (a non-strict conformance class, W8 / format §8.4): write the convex interval `[min, max)` (over-including the gap), and record an `over_included_rows` count per affected band in the receipt's `substitutions` (W10), so the degradation is quantified and the file is self-describing as `best_effort`-only.

> Most real selection is monotonic (a feature that appears at coarse scale remains visible when zooming in), so the contiguity constraint is naturally satisfied. The constraint exists to keep the universal Tier-1 representation honest where selection is non-monotonic, rather than silently over-including.

### W6.4 Scale-range contiguity (selection)

`selection_bands` ranges **MUST** be contiguous and non-overlapping under the half-open convention of format §4.7, validated independently of geometric levels (§6.4.1). The two axes need not share boundaries.

### W6.5 Agreement

When present, `predicate_ast` and `predicate_sql` for a band **MUST** be semantically equivalent to the rule that produced that band's contribution to the visibility columns (§6.3). The writer guarantees this by deriving all tiers from one authored rule.

---

## W7. Embedded index obligations

### W7.1 Framing

When configured to build an index, the writer **MUST** place each index blob in the file bytes **before the Parquet footer**, outside the byte ranges referenced by any column chunk or by the footer, so unaware readers never read it (§7.2). The placement technique: write the Parquet body and footer, then insert the blob between the last row group and the footer; the footer's column-chunk offsets reference earlier bytes and are unaffected, and the footer's location is recomputed by readers from the trailing footer-length field (§7.2).

Each blob **MUST** begin with the 16-byte self-identifying header (§7.3): magic `GPLD`, `header_version` (uint16 LE), `kind_code` (uint16 LE), `payload_length` (uint64 LE). The writer **MUST** record in `indexes[]` the `kind`, the `footer_offset` (bytes from footer start, backward, to blob start — chosen for rewrite survival), and the blob `length` (§4.5 of the format spec).

### W7.2 Kind dispatch

The writer maintains an **index-builder registry** keyed by `kind` (§7.4): `hilbert_rtree` (default), `rtree_scale`, `kdtree`, `grid`, `quadtree`, `hilbert_range`. The writer **MUST** be able to build each kind it is willing to emit.

**Building `rtree_scale` (§7.4.1).** The writer builds a static, packed, bottom-up R-tree over 3D boxes — each leaf `(minx,miny,maxx,maxy,min_scale,max_scale)` — in Hilbert leaf order, serialized per the §7.4.1 byte layout. The writer **MUST**:

- set each leaf's spatial box equal to the row's bbox covering value (in `canonical_crs`, §7.6) and each leaf's scale interval equal to the row's stamped `vis_min_scale`/`vis_max_scale` (W11, §7.6); the interval is half-open `[vis_min_scale, vis_max_scale)` (format §4.7);
- emit the nodes in the **positional packing** the format's tree-navigation rule (§7.4.1) requires, so the tree is descendable without child pointers: nodes within each level in Hilbert order; the children of the internal node at index `i` on level `L` are the contiguous run of up to `node_size` nodes on level `L−1` starting at index `i × node_size` (final node of a level may be short); level counts `count(L) = ceil(count(L−1) / node_size)`, top level a single root;
- union all six bounds at internal nodes (spatial as bbox, scale as the half-open `[min(child min_scale), max(child max_scale))`);
- record `node_size`, `coord_type`, `scale_type`, and `scale_convention` in the descriptor `params`.

**Coordinate/scale precision.** The writer's **default is float64 for both** `coord_type` and `scale_type` (full precision; index usable beyond display). The writer **MAY** offer float32 for either as a size optimization for earth-scale outputs, but float32 is opt-in and never the default. Because building `rtree_scale` requires the visibility columns, the writer **MUST** stamp visibility (W6) before building this index.

**Sharding (earth scale).** A writer **MAY** emit one file per spatial shard, each carrying its own `rtree_scale` over its subtree (§7.4.1). The writer is responsible only for per-file indexes; cross-file routing is a catalog-layer concern outside this specification.

### W7.3 Multiple indexes

The writer **MAY** emit multiple index blobs in one file (e.g. `hilbert_rtree` for universal readers plus `rtree_scale` for advanced readers), each a separate blob and descriptor (§7.7).

### W7.4 Missing builder

If a configured index `kind` has no available builder, the writer **MUST** follow the fail-loud rule (W8): fail in `strict` mode; in `best_effort` mode it MAY omit that index and record the omission in `substitutions`. It MUST NOT emit a blob of a different kind than requested without recording it.

---

## W8. Failure mode — loud by default

`mode` selects between two **conformance classes** (format §8.4). In **`strict`** (default), if any configured backend (simplification method or index builder) is unavailable, any required external tool is missing, or any row would need a non-contiguous visibility interval (W6.3), the writer **MUST** fail with a clear error naming the missing capability or affected rows; a `strict` file satisfies every invariant exactly and `substitutions[]` is empty. The writer **MAY** offer **`mode: best_effort`**, a non-strict class which substitutes the nearest available capability (e.g. a simpler simplification method, omitting an index) and/or writes the convex visibility interval for non-contiguous rows (W6.3), but **MUST NOT** substitute silently — every substitution **MUST** be recorded in the receipt's `substitutions[]` (W10, including an `over_included_rows` count for the visibility case), and any resulting change to a declared `method`/`kind` **MUST** be reflected in the declarative metadata so the receipt and recipe agree (§4.6.2). A `best_effort` file is conformant only as `best_effort`. Silently delivering a different result than requested is non-conformant in either class (§8.4).

---

## W9. Source fingerprint

The writer **MUST** compute `source.fingerprint = { algorithm: "sha256", value: <hex>, scope: <scope> }` (§4.6.1), where `scope` is `"input_file"` (digest of raw input bytes) or `"canonical_geometry"` (digest of canonicalized primary geometry + attribute payload, for inputs without a single stable file). Computing the fingerprint **requires a full read of the input** and is REQUIRED, not optional. The fingerprint is the proof of which input produced the file.

---

## W10. Processing receipt

The writer **MUST** emit the `processing` object (§4.6) capturing what it actually did:

- `writer` (name + version), `spec_version`, `written_at` (ISO-8601 UTC), `mode`.
- `source`: `format`, `path_hint`, `input_rows`, `input_crs`, `fingerprint` (W9).
- `ordering_applied`: `curve`, `sort_point`, realized `row_groups_written`, `rows_per_group`.
- `simplification_crs` (if any geometric level built).
- `selection_bands[]`: per band, the **executed** query, the **matched_rows** count, and the engine.
- `geometric_levels_built[]`: per level, method, backend+version, tolerance in CRS units, input/output average vertex counts.
- `indexes_built[]`: per index, kind and entry count.
- `substitutions[]`: every best-effort substitution `{ requested, substituted, reason }` (a visibility over-inclusion entry additionally carries `over_included_rows` and the affected `band`, §6.3); empty in strict mode.

The receipt is the file's permanent, inspectable audit trail. It exists so any GP-LOD file can be reproduced and so any degradation is surfaced rather than hidden (principle 7, §2).

---

## W11. Post-write validation (agreement invariants)

Some invariants are guaranteed **by construction** (the writer cannot violate them if it follows the pipeline) and others are **verified by re-reading** the finished file. The writer **MUST** ensure both classes hold. Note that proving *abstract* semantic equivalence of two predicates is undecidable in general, so selection agreement is guaranteed by construction and *checked* instance-by-instance over the data — not asserted as abstract equivalence.

**Guaranteed by construction:**

1. **Selection-tier agreement** — because the writer derives all present tiers (columns, AST, SQL) from one authored rule (W6.2, §6.3/§6.5), they agree by construction. The writer **MUST** additionally *check* this instance-by-instance (next list, item 3).
2. **Receipt–recipe agreement** — the declarative blocks do not contradict the receipt; any substitution recorded in `substitutions[]` is reflected in the corresponding declared `method`/`kind` (§4.6.2).

**Verified by re-reading the finished file:**

1. **GeoParquet validity** — the output passes as valid GeoParquet; the primary column is full-resolution and standard-encoded (W4.1).
2. **Scale contiguity** — geometric and selection ranges are each contiguous and non-overlapping under the half-open convention (W5.4, W6.4, format §4.7); per-row visibility intervals are contiguous (W6.3) — except for `best_effort` over-included rows, which are counted in `substitutions`.
3. **Selection mask agreement (instance-level)** — for each band, re-evaluate each *present* tier (AST and/or SQL) over the data and confirm it yields the **same per-row boolean mask** as the rule that produced the stamped visibility columns; equivalently, confirm at every row that `vis_min_scale ≤ S < vis_max_scale` matches band membership for the sampled/representative scales (format §6.3). This is the checkable form of "agreement"; it does not attempt to prove abstract equivalence.
4. **Index agreement** — every embedded index is consistent with the actual row order and geometry; for any `rtree_scale`, leaf spatial boxes equal the per-row covering boxes and leaf scale spans equal the stamped `vis_min_scale`/`vis_max_scale`, and the positional packing (W7.2/§7.4.1) is well-formed (level counts and child runs check out) — all row-by-row checkable (§7.6).

A file failing any of these MUST NOT be presented as a conformant GP-LOD file (in the relevant class — `strict` or `best_effort`, W8).

---

## W12. Reader-side contract the writer enables (informative)

The writer's output is designed so a frontend renders by metadata alone, with no client-side simplification or query evaluation:

1. Read the Parquet footer (and any embedded index the reader understands).
2. Prune row groups by bbox covering statistics (or the index) against the viewport.
3. Select the geometric level column for the current scale (§5.5).
4. Filter rows by `vis_min_scale ≤ S < vis_max_scale` (Tier 1, half-open — format §4.7/§6.1) — a numeric range the engine prunes natively. (Advanced readers MAY instead apply Tier 2/3 for live override.)
5. Fetch only the chosen geometry column chunk(s) plus needed attribute columns, only for surviving row groups — over HTTP, as byte-range requests. To keep round-trips low, a reader SHOULD issue a single combined tail GET for the footer + embedded index and coalesce adjacent column-chunk ranges (format §9.2).

This is the columnar analogue of vector-tile fetching: "pull only the geometry for this zoom and area," but retaining the full queryable attribute table and full-resolution primary geometry that tiles discard. Spatial fetch granularity is the row group (not an arbitrary rectangle), so its precision depends on the quality of the writer's ordering and row-group sizing (W4.2, W4.3).

---

## W13. Conformance

- **Core writer:** performs W3 stages 1–7, 9–10, 12–13; emits valid GeoParquet + `geo_lod` + visibility columns + ordering + bbox covering + receipt + fingerprint. Geometric levels and embedded indexes OPTIONAL.
- **Extended writer:** additionally builds one or more geometric levels and/or one or more embedded index kinds.

A Core writer is sufficient to produce a fully useful GP-LOD file: selection-based multi-scale rendering works from the visibility columns and bbox pruning alone. Geometric levels and indexes are refinements whose cost/benefit is per-dataset and visible in the receipt.

---

*End of writer specification draft 0.1.1.*
