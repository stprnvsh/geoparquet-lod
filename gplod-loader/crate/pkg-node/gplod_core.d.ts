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
