/* tslint:disable */
/* eslint-disable */

export class GpLodFile {
    free(): void;
    [Symbol.dispose](): void;
    /**
     * Parse the Parquet footer + `geo`/`geo_lod` metadata (no column decode yet).
     */
    constructor(bytes: Uint8Array);
    /**
     * Read the bbox covering struct column as flat `[minx,miny,maxx,maxy, ...]`.
     */
    readBbox(bbox_col: string): Float64Array;
    /**
     * Read a Float64 column (e.g. `vis_min_scale`) across all row groups.
     */
    readF64(name: string): Float64Array;
    /**
     * Read a GeoArrow struct-of-arrays (SoA) geometry column directly into GPU-ready binary —
     * interleaved [x0,y0,x1,y1,…] positions + per-feature `startIndices` (and ring/poly starts
     * for polygons), with NO WKB parse.  The list offsets ARE the deck.gl startIndices.
     * Geometry kind: 1=point, 2=polygon, 3=line.
     */
    readSoa(name: string): SoaColumn;
    /**
     * Read a UTF-8 string column as packed bytes + u32 offsets (n+1); JS slices to strings.
     */
    readUtf8(name: string): WkbColumn;
    /**
     * Read a binary (WKB) column as packed bytes + u32 offsets (n+1).
     */
    readWkb(name: string): WkbColumn;
    /**
     * Extract the `rtree_scale` payload from the footer-external blob (§7.2), if present.
     */
    rtreeScalePayload(): Uint8Array | undefined;
    readonly geo: string;
    readonly geoLod: string;
    readonly numRows: number;
}

export class GpLodIndex {
    free(): void;
    [Symbol.dispose](): void;
    /**
     * Parse the rtree_scale payload (the bytes after the 16-byte GPLD blob header).
     */
    constructor(payload: Uint8Array);
    /**
     * Row positions overlapping the viewport rectangle and visible at `scale`
     * (fused space+scale pruning in one descent).
     */
    query(min_x: number, min_y: number, max_x: number, max_y: number, scale: number): Uint32Array;
    /**
     * Convenience: same query but the scale is derived from a Web-Mercator zoom.
     */
    query_zoom(min_x: number, min_y: number, max_x: number, max_y: number, zoom: number): Uint32Array;
    readonly num_items: number;
    readonly num_levels: number;
}

export class GpLodPlan {
    free(): void;
    [Symbol.dispose](): void;
    /**
     * Byte ranges [start, len, start, len, ...] of the leaf column chunks in row group `i`
     * whose top-level name is in `names` (a struct like `bbox` contributes all 4 leaf chunks).
     * This is the per-column projection: fetch only these bytes, not the whole row group.
     */
    columnRanges(i: number, names: string[]): Float64Array;
    /**
     * Parse the footer from a tail fetch (must contain the whole footer).  `file_len`
     * is the true file size (from the suffix range's Content-Range header).
     */
    constructor(tail: Uint8Array, file_len: number);
    /**
     * [minx, miny, maxx, maxy] for row group `i` from the bbox covering child stats (or empty).
     */
    rowGroupBbox(i: number): Float64Array;
    /**
     * Byte span [start, end) covering all column chunks of row group `i` (for one range GET).
     */
    rowGroupByteRange(i: number): Float64Array;
    /**
     * [min_vis_min, max_vis_max] scale span for row group `i` (or empty).
     */
    rowGroupScale(i: number): Float64Array;
    /**
     * [start, length] of the embedded rtree_scale blob (footer-external), or empty.
     */
    rtreeScaleRange(): Float64Array;
    /**
     * Decode the surviving row groups (sparse) and select rows by viewport + scale.
     */
    streamQuery(seg_offsets: Float64Array, seg_lens: Uint32Array, seg_bytes: Uint8Array, rg_indices: Uint32Array, geom_column: string, attribute: string | null | undefined, min_x: number, min_y: number, max_x: number, max_y: number, scale: number): StreamResult;
    readonly bboxColumn: string;
    readonly geo: string;
    readonly geoLod: string;
    readonly numRowGroups: number;
    readonly numRows: number;
    readonly visMaxColumn: string;
    readonly visMinColumn: string;
}

export class PathBinary {
    private constructor();
    free(): void;
    [Symbol.dispose](): void;
    readonly length: number;
    readonly positions: Float64Array;
    readonly startIndices: Uint32Array;
    readonly vertexCount: number;
}

export class PolygonBinary {
    private constructor();
    free(): void;
    [Symbol.dispose](): void;
    readonly length: number;
    readonly polygonIndices: Uint32Array;
    readonly positions: Float64Array;
    readonly primitivePolygonIndices: Uint32Array;
}

/**
 * GPU-ready geometry decoded from a GeoArrow SoA column (M2 reader): interleaved positions and
 * the offset buffers deck.gl/kepler ingest directly — no WKB parse.
 */
export class SoaColumn {
    private constructor();
    free(): void;
    [Symbol.dispose](): void;
    readonly kind: number;
    readonly polyStarts: Uint32Array;
    readonly positions: Float64Array;
    readonly ringStarts: Uint32Array;
    readonly startIndices: Uint32Array;
}

export class StreamResult {
    private constructor();
    free(): void;
    [Symbol.dispose](): void;
    readonly attrBuffer: Uint8Array;
    readonly attrF64: Float64Array;
    readonly attrKind: number;
    readonly attrOffsets: Uint32Array;
    readonly count: number;
    readonly geomKind: number;
    readonly polygonIndices: Uint32Array;
    readonly positions: Float64Array;
    readonly primitivePolygonIndices: Uint32Array;
    readonly startIndices: Uint32Array;
}

export class WkbColumn {
    private constructor();
    free(): void;
    [Symbol.dispose](): void;
    readonly buffer: Uint8Array;
    readonly offsets: Uint32Array;
}

export function scale_to_zoom(scale: number): number;

/**
 * Tier-1 + viewport bbox filter without an index.
 */
export function select_bbox_scale(bounds: Float64Array, vis_min: Float64Array, vis_max: Float64Array, min_x: number, min_y: number, max_x: number, max_y: number, scale: number): Uint32Array;

export function setup(): void;

/**
 * Tier-1 selection without an index (range filter on the visibility columns).
 */
export function tier1_select(vis_min: Float64Array, vis_max: Float64Array, scale: number): Uint32Array;

/**
 * PathLayer binary for the selected line rows.
 */
export function wkb_lines_to_path(wkb_buf: Uint8Array, offsets: Uint32Array, indices: Uint32Array): PathBinary;

/**
 * Interleaved `[x0,y0,...]` for the selected point rows (ScatterplotLayer).
 */
export function wkb_points_to_interleaved(wkb_buf: Uint8Array, offsets: Uint32Array, indices: Uint32Array): Float64Array;

/**
 * PolygonLayer binary for the selected polygon rows.
 */
export function wkb_polygons_to_binary(wkb_buf: Uint8Array, offsets: Uint32Array, indices: Uint32Array): PolygonBinary;

export function zoom_to_scale(zoom: number): number;

export type InitInput = RequestInfo | URL | Response | BufferSource | WebAssembly.Module;

export interface InitOutput {
    readonly memory: WebAssembly.Memory;
    readonly __wbg_gplodfile_free: (a: number, b: number) => void;
    readonly __wbg_gplodindex_free: (a: number, b: number) => void;
    readonly __wbg_gplodplan_free: (a: number, b: number) => void;
    readonly __wbg_pathbinary_free: (a: number, b: number) => void;
    readonly __wbg_polygonbinary_free: (a: number, b: number) => void;
    readonly __wbg_soacolumn_free: (a: number, b: number) => void;
    readonly __wbg_streamresult_free: (a: number, b: number) => void;
    readonly __wbg_wkbcolumn_free: (a: number, b: number) => void;
    readonly gplodfile_geo: (a: number, b: number) => void;
    readonly gplodfile_geoLod: (a: number, b: number) => void;
    readonly gplodfile_new: (a: number, b: number, c: number) => void;
    readonly gplodfile_numRows: (a: number) => number;
    readonly gplodfile_readBbox: (a: number, b: number, c: number, d: number) => void;
    readonly gplodfile_readF64: (a: number, b: number, c: number, d: number) => void;
    readonly gplodfile_readSoa: (a: number, b: number, c: number, d: number) => void;
    readonly gplodfile_readUtf8: (a: number, b: number, c: number, d: number) => void;
    readonly gplodfile_readWkb: (a: number, b: number, c: number, d: number) => void;
    readonly gplodfile_rtreeScalePayload: (a: number, b: number) => void;
    readonly gplodindex_new: (a: number, b: number, c: number) => void;
    readonly gplodindex_num_items: (a: number) => number;
    readonly gplodindex_num_levels: (a: number) => number;
    readonly gplodindex_query: (a: number, b: number, c: number, d: number, e: number, f: number) => number;
    readonly gplodindex_query_zoom: (a: number, b: number, c: number, d: number, e: number, f: number) => number;
    readonly gplodplan_bboxColumn: (a: number, b: number) => void;
    readonly gplodplan_columnRanges: (a: number, b: number, c: number, d: number) => number;
    readonly gplodplan_geo: (a: number, b: number) => void;
    readonly gplodplan_geoLod: (a: number, b: number) => void;
    readonly gplodplan_new: (a: number, b: number, c: number, d: number) => void;
    readonly gplodplan_numRowGroups: (a: number) => number;
    readonly gplodplan_numRows: (a: number) => number;
    readonly gplodplan_rowGroupBbox: (a: number, b: number) => number;
    readonly gplodplan_rowGroupByteRange: (a: number, b: number) => number;
    readonly gplodplan_rowGroupScale: (a: number, b: number) => number;
    readonly gplodplan_rtreeScaleRange: (a: number) => number;
    readonly gplodplan_streamQuery: (a: number, b: number, c: number, d: number, e: number, f: number, g: number, h: number, i: number, j: number, k: number, l: number, m: number, n: number, o: number, p: number, q: number, r: number, s: number) => void;
    readonly gplodplan_visMaxColumn: (a: number, b: number) => void;
    readonly gplodplan_visMinColumn: (a: number, b: number) => void;
    readonly pathbinary_length: (a: number) => number;
    readonly pathbinary_positions: (a: number) => number;
    readonly pathbinary_startIndices: (a: number) => number;
    readonly pathbinary_vertexCount: (a: number) => number;
    readonly polygonbinary_length: (a: number) => number;
    readonly polygonbinary_polygonIndices: (a: number) => number;
    readonly polygonbinary_positions: (a: number) => number;
    readonly polygonbinary_primitivePolygonIndices: (a: number) => number;
    readonly select_bbox_scale: (a: number, b: number, c: number, d: number, e: number, f: number, g: number, h: number, i: number, j: number, k: number) => number;
    readonly setup: () => void;
    readonly soacolumn_kind: (a: number) => number;
    readonly soacolumn_polyStarts: (a: number) => number;
    readonly soacolumn_positions: (a: number) => number;
    readonly soacolumn_ringStarts: (a: number) => number;
    readonly soacolumn_startIndices: (a: number) => number;
    readonly streamresult_attrBuffer: (a: number) => number;
    readonly streamresult_attrF64: (a: number) => number;
    readonly streamresult_attrKind: (a: number) => number;
    readonly streamresult_attrOffsets: (a: number) => number;
    readonly streamresult_count: (a: number) => number;
    readonly streamresult_geomKind: (a: number) => number;
    readonly streamresult_polygonIndices: (a: number) => number;
    readonly streamresult_positions: (a: number) => number;
    readonly streamresult_primitivePolygonIndices: (a: number) => number;
    readonly streamresult_startIndices: (a: number) => number;
    readonly tier1_select: (a: number, b: number, c: number, d: number, e: number) => number;
    readonly wkb_lines_to_path: (a: number, b: number, c: number, d: number, e: number, f: number) => number;
    readonly wkb_points_to_interleaved: (a: number, b: number, c: number, d: number, e: number, f: number) => number;
    readonly wkb_polygons_to_binary: (a: number, b: number, c: number, d: number, e: number, f: number) => number;
    readonly wkbcolumn_buffer: (a: number) => number;
    readonly wkbcolumn_offsets: (a: number) => number;
    readonly scale_to_zoom: (a: number) => number;
    readonly zoom_to_scale: (a: number) => number;
    readonly __wbindgen_export: (a: number, b: number) => number;
    readonly __wbindgen_export2: (a: number, b: number, c: number, d: number) => number;
    readonly __wbindgen_add_to_stack_pointer: (a: number) => number;
    readonly __wbindgen_export3: (a: number, b: number, c: number) => void;
}

export type SyncInitInput = BufferSource | WebAssembly.Module;

/**
 * Instantiates the given `module`, which can either be bytes or
 * a precompiled `WebAssembly.Module`.
 *
 * @param {{ module: SyncInitInput }} module - Passing `SyncInitInput` directly is deprecated.
 *
 * @returns {InitOutput}
 */
export function initSync(module: { module: SyncInitInput } | SyncInitInput): InitOutput;

/**
 * If `module_or_path` is {RequestInfo} or {URL}, makes a request and
 * for everything else, calls `WebAssembly.instantiate` directly.
 *
 * @param {{ module_or_path: InitInput | Promise<InitInput> }} module_or_path - Passing `InitInput` directly is deprecated.
 *
 * @returns {Promise<InitOutput>}
 */
export default function __wbg_init (module_or_path?: { module_or_path: InitInput | Promise<InitInput> } | InitInput | Promise<InitInput>): Promise<InitOutput>;
