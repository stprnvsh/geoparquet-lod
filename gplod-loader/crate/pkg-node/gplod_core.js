/* @ts-self-types="./gplod_core.d.ts" */

class GpLodFile {
    __destroy_into_raw() {
        const ptr = this.__wbg_ptr;
        this.__wbg_ptr = 0;
        GpLodFileFinalization.unregister(this);
        return ptr;
    }
    free() {
        const ptr = this.__destroy_into_raw();
        wasm.__wbg_gplodfile_free(ptr, 0);
    }
    /**
     * @returns {string}
     */
    get geo() {
        let deferred1_0;
        let deferred1_1;
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            wasm.gplodfile_geo(retptr, this.__wbg_ptr);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            deferred1_0 = r0;
            deferred1_1 = r1;
            return getStringFromWasm0(r0, r1);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
            wasm.__wbindgen_export3(deferred1_0, deferred1_1, 1);
        }
    }
    /**
     * @returns {string}
     */
    get geoLod() {
        let deferred1_0;
        let deferred1_1;
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            wasm.gplodfile_geoLod(retptr, this.__wbg_ptr);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            deferred1_0 = r0;
            deferred1_1 = r1;
            return getStringFromWasm0(r0, r1);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
            wasm.__wbindgen_export3(deferred1_0, deferred1_1, 1);
        }
    }
    /**
     * Parse the Parquet footer + `geo`/`geo_lod` metadata (no column decode yet).
     * @param {Uint8Array} bytes
     */
    constructor(bytes) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passArray8ToWasm0(bytes, wasm.__wbindgen_export);
            const len0 = WASM_VECTOR_LEN;
            wasm.gplodfile_new(retptr, ptr0, len0);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            this.__wbg_ptr = r0;
            GpLodFileFinalization.register(this, this.__wbg_ptr, this);
            return this;
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * @returns {number}
     */
    get numRows() {
        const ret = wasm.gplodfile_numRows(this.__wbg_ptr);
        return ret >>> 0;
    }
    /**
     * Read the bbox covering struct column as flat `[minx,miny,maxx,maxy, ...]`.
     * @param {string} bbox_col
     * @returns {Float64Array}
     */
    readBbox(bbox_col) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passStringToWasm0(bbox_col, wasm.__wbindgen_export, wasm.__wbindgen_export2);
            const len0 = WASM_VECTOR_LEN;
            wasm.gplodfile_readBbox(retptr, this.__wbg_ptr, ptr0, len0);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            return takeObject(r0);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * Read a Float64 column (e.g. `vis_min_scale`) across all row groups.
     * @param {string} name
     * @returns {Float64Array}
     */
    readF64(name) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passStringToWasm0(name, wasm.__wbindgen_export, wasm.__wbindgen_export2);
            const len0 = WASM_VECTOR_LEN;
            wasm.gplodfile_readF64(retptr, this.__wbg_ptr, ptr0, len0);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            return takeObject(r0);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * Read a GeoArrow struct-of-arrays (SoA) geometry column directly into GPU-ready binary —
     * interleaved [x0,y0,x1,y1,…] positions + per-feature `startIndices` (and ring/poly starts
     * for polygons), with NO WKB parse.  The list offsets ARE the deck.gl startIndices.
     * Geometry kind: 1=point, 2=polygon, 3=line.
     * @param {string} name
     * @returns {SoaColumn}
     */
    readSoa(name) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passStringToWasm0(name, wasm.__wbindgen_export, wasm.__wbindgen_export2);
            const len0 = WASM_VECTOR_LEN;
            wasm.gplodfile_readSoa(retptr, this.__wbg_ptr, ptr0, len0);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            return SoaColumn.__wrap(r0);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * Read a UTF-8 string column as packed bytes + u32 offsets (n+1); JS slices to strings.
     * @param {string} name
     * @returns {WkbColumn}
     */
    readUtf8(name) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passStringToWasm0(name, wasm.__wbindgen_export, wasm.__wbindgen_export2);
            const len0 = WASM_VECTOR_LEN;
            wasm.gplodfile_readUtf8(retptr, this.__wbg_ptr, ptr0, len0);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            return WkbColumn.__wrap(r0);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * Read a binary (WKB) column as packed bytes + u32 offsets (n+1).
     * @param {string} name
     * @returns {WkbColumn}
     */
    readWkb(name) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passStringToWasm0(name, wasm.__wbindgen_export, wasm.__wbindgen_export2);
            const len0 = WASM_VECTOR_LEN;
            wasm.gplodfile_readWkb(retptr, this.__wbg_ptr, ptr0, len0);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            return WkbColumn.__wrap(r0);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * Extract the `rtree_scale` payload from the footer-external blob (§7.2), if present.
     * @returns {Uint8Array | undefined}
     */
    rtreeScalePayload() {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            wasm.gplodfile_rtreeScalePayload(retptr, this.__wbg_ptr);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            return takeObject(r0);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
}
if (Symbol.dispose) GpLodFile.prototype[Symbol.dispose] = GpLodFile.prototype.free;
exports.GpLodFile = GpLodFile;

class GpLodIndex {
    __destroy_into_raw() {
        const ptr = this.__wbg_ptr;
        this.__wbg_ptr = 0;
        GpLodIndexFinalization.unregister(this);
        return ptr;
    }
    free() {
        const ptr = this.__destroy_into_raw();
        wasm.__wbg_gplodindex_free(ptr, 0);
    }
    /**
     * Parse the rtree_scale payload (the bytes after the 16-byte GPLD blob header).
     * @param {Uint8Array} payload
     */
    constructor(payload) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passArray8ToWasm0(payload, wasm.__wbindgen_export);
            const len0 = WASM_VECTOR_LEN;
            wasm.gplodindex_new(retptr, ptr0, len0);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            this.__wbg_ptr = r0;
            GpLodIndexFinalization.register(this, this.__wbg_ptr, this);
            return this;
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * @returns {number}
     */
    get num_items() {
        const ret = wasm.gplodindex_num_items(this.__wbg_ptr);
        return ret >>> 0;
    }
    /**
     * @returns {number}
     */
    get num_levels() {
        const ret = wasm.gplodindex_num_levels(this.__wbg_ptr);
        return ret >>> 0;
    }
    /**
     * Row positions overlapping the viewport rectangle and visible at `scale`
     * (fused space+scale pruning in one descent).
     * @param {number} min_x
     * @param {number} min_y
     * @param {number} max_x
     * @param {number} max_y
     * @param {number} scale
     * @returns {Uint32Array}
     */
    query(min_x, min_y, max_x, max_y, scale) {
        const ret = wasm.gplodindex_query(this.__wbg_ptr, min_x, min_y, max_x, max_y, scale);
        return takeObject(ret);
    }
    /**
     * Convenience: same query but the scale is derived from a Web-Mercator zoom.
     * @param {number} min_x
     * @param {number} min_y
     * @param {number} max_x
     * @param {number} max_y
     * @param {number} zoom
     * @returns {Uint32Array}
     */
    query_zoom(min_x, min_y, max_x, max_y, zoom) {
        const ret = wasm.gplodindex_query_zoom(this.__wbg_ptr, min_x, min_y, max_x, max_y, zoom);
        return takeObject(ret);
    }
}
if (Symbol.dispose) GpLodIndex.prototype[Symbol.dispose] = GpLodIndex.prototype.free;
exports.GpLodIndex = GpLodIndex;

class GpLodPlan {
    __destroy_into_raw() {
        const ptr = this.__wbg_ptr;
        this.__wbg_ptr = 0;
        GpLodPlanFinalization.unregister(this);
        return ptr;
    }
    free() {
        const ptr = this.__destroy_into_raw();
        wasm.__wbg_gplodplan_free(ptr, 0);
    }
    /**
     * @returns {string}
     */
    get bboxColumn() {
        let deferred1_0;
        let deferred1_1;
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            wasm.gplodplan_bboxColumn(retptr, this.__wbg_ptr);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            deferred1_0 = r0;
            deferred1_1 = r1;
            return getStringFromWasm0(r0, r1);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
            wasm.__wbindgen_export3(deferred1_0, deferred1_1, 1);
        }
    }
    /**
     * Byte ranges [start, len, start, len, ...] of the leaf column chunks in row group `i`
     * whose top-level name is in `names` (a struct like `bbox` contributes all 4 leaf chunks).
     * This is the per-column projection: fetch only these bytes, not the whole row group.
     * @param {number} i
     * @param {string[]} names
     * @returns {Float64Array}
     */
    columnRanges(i, names) {
        const ptr0 = passArrayJsValueToWasm0(names, wasm.__wbindgen_export);
        const len0 = WASM_VECTOR_LEN;
        const ret = wasm.gplodplan_columnRanges(this.__wbg_ptr, i, ptr0, len0);
        return takeObject(ret);
    }
    /**
     * @returns {string}
     */
    get geo() {
        let deferred1_0;
        let deferred1_1;
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            wasm.gplodplan_geo(retptr, this.__wbg_ptr);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            deferred1_0 = r0;
            deferred1_1 = r1;
            return getStringFromWasm0(r0, r1);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
            wasm.__wbindgen_export3(deferred1_0, deferred1_1, 1);
        }
    }
    /**
     * @returns {string}
     */
    get geoLod() {
        let deferred1_0;
        let deferred1_1;
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            wasm.gplodplan_geoLod(retptr, this.__wbg_ptr);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            deferred1_0 = r0;
            deferred1_1 = r1;
            return getStringFromWasm0(r0, r1);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
            wasm.__wbindgen_export3(deferred1_0, deferred1_1, 1);
        }
    }
    /**
     * Parse the footer from a tail fetch (must contain the whole footer).  `file_len`
     * is the true file size (from the suffix range's Content-Range header).
     * @param {Uint8Array} tail
     * @param {number} file_len
     */
    constructor(tail, file_len) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passArray8ToWasm0(tail, wasm.__wbindgen_export);
            const len0 = WASM_VECTOR_LEN;
            wasm.gplodplan_new(retptr, ptr0, len0, file_len);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            this.__wbg_ptr = r0;
            GpLodPlanFinalization.register(this, this.__wbg_ptr, this);
            return this;
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * @returns {number}
     */
    get numRowGroups() {
        const ret = wasm.gplodplan_numRowGroups(this.__wbg_ptr);
        return ret >>> 0;
    }
    /**
     * @returns {number}
     */
    get numRows() {
        const ret = wasm.gplodplan_numRows(this.__wbg_ptr);
        return ret >>> 0;
    }
    /**
     * [minx, miny, maxx, maxy] for row group `i` from the bbox covering child stats (or empty).
     * @param {number} i
     * @returns {Float64Array}
     */
    rowGroupBbox(i) {
        const ret = wasm.gplodplan_rowGroupBbox(this.__wbg_ptr, i);
        return takeObject(ret);
    }
    /**
     * Byte span [start, end) covering all column chunks of row group `i` (for one range GET).
     * @param {number} i
     * @returns {Float64Array}
     */
    rowGroupByteRange(i) {
        const ret = wasm.gplodplan_rowGroupByteRange(this.__wbg_ptr, i);
        return takeObject(ret);
    }
    /**
     * [min_vis_min, max_vis_max] scale span for row group `i` (or empty).
     * @param {number} i
     * @returns {Float64Array}
     */
    rowGroupScale(i) {
        const ret = wasm.gplodplan_rowGroupScale(this.__wbg_ptr, i);
        return takeObject(ret);
    }
    /**
     * [start, length] of the embedded rtree_scale blob (footer-external), or empty.
     * @returns {Float64Array}
     */
    rtreeScaleRange() {
        const ret = wasm.gplodplan_rtreeScaleRange(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * Decode the surviving row groups (sparse) and select rows by viewport + scale.
     * @param {Float64Array} seg_offsets
     * @param {Uint32Array} seg_lens
     * @param {Uint8Array} seg_bytes
     * @param {Uint32Array} rg_indices
     * @param {string} geom_column
     * @param {string | null | undefined} attribute
     * @param {number} min_x
     * @param {number} min_y
     * @param {number} max_x
     * @param {number} max_y
     * @param {number} scale
     * @returns {StreamResult}
     */
    streamQuery(seg_offsets, seg_lens, seg_bytes, rg_indices, geom_column, attribute, min_x, min_y, max_x, max_y, scale) {
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            const ptr0 = passArrayF64ToWasm0(seg_offsets, wasm.__wbindgen_export);
            const len0 = WASM_VECTOR_LEN;
            const ptr1 = passArray32ToWasm0(seg_lens, wasm.__wbindgen_export);
            const len1 = WASM_VECTOR_LEN;
            const ptr2 = passArray8ToWasm0(seg_bytes, wasm.__wbindgen_export);
            const len2 = WASM_VECTOR_LEN;
            const ptr3 = passArray32ToWasm0(rg_indices, wasm.__wbindgen_export);
            const len3 = WASM_VECTOR_LEN;
            const ptr4 = passStringToWasm0(geom_column, wasm.__wbindgen_export, wasm.__wbindgen_export2);
            const len4 = WASM_VECTOR_LEN;
            var ptr5 = isLikeNone(attribute) ? 0 : passStringToWasm0(attribute, wasm.__wbindgen_export, wasm.__wbindgen_export2);
            var len5 = WASM_VECTOR_LEN;
            wasm.gplodplan_streamQuery(retptr, this.__wbg_ptr, ptr0, len0, ptr1, len1, ptr2, len2, ptr3, len3, ptr4, len4, ptr5, len5, min_x, min_y, max_x, max_y, scale);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            var r2 = getDataViewMemory0().getInt32(retptr + 4 * 2, true);
            if (r2) {
                throw takeObject(r1);
            }
            return StreamResult.__wrap(r0);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
        }
    }
    /**
     * @returns {string}
     */
    get visMaxColumn() {
        let deferred1_0;
        let deferred1_1;
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            wasm.gplodplan_visMaxColumn(retptr, this.__wbg_ptr);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            deferred1_0 = r0;
            deferred1_1 = r1;
            return getStringFromWasm0(r0, r1);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
            wasm.__wbindgen_export3(deferred1_0, deferred1_1, 1);
        }
    }
    /**
     * @returns {string}
     */
    get visMinColumn() {
        let deferred1_0;
        let deferred1_1;
        try {
            const retptr = wasm.__wbindgen_add_to_stack_pointer(-16);
            wasm.gplodplan_visMinColumn(retptr, this.__wbg_ptr);
            var r0 = getDataViewMemory0().getInt32(retptr + 4 * 0, true);
            var r1 = getDataViewMemory0().getInt32(retptr + 4 * 1, true);
            deferred1_0 = r0;
            deferred1_1 = r1;
            return getStringFromWasm0(r0, r1);
        } finally {
            wasm.__wbindgen_add_to_stack_pointer(16);
            wasm.__wbindgen_export3(deferred1_0, deferred1_1, 1);
        }
    }
}
if (Symbol.dispose) GpLodPlan.prototype[Symbol.dispose] = GpLodPlan.prototype.free;
exports.GpLodPlan = GpLodPlan;

class PathBinary {
    static __wrap(ptr) {
        const obj = Object.create(PathBinary.prototype);
        obj.__wbg_ptr = ptr;
        PathBinaryFinalization.register(obj, obj.__wbg_ptr, obj);
        return obj;
    }
    __destroy_into_raw() {
        const ptr = this.__wbg_ptr;
        this.__wbg_ptr = 0;
        PathBinaryFinalization.unregister(this);
        return ptr;
    }
    free() {
        const ptr = this.__destroy_into_raw();
        wasm.__wbg_pathbinary_free(ptr, 0);
    }
    /**
     * @returns {number}
     */
    get length() {
        const ret = wasm.pathbinary_length(this.__wbg_ptr);
        return ret >>> 0;
    }
    /**
     * @returns {Float64Array}
     */
    get positions() {
        const ret = wasm.pathbinary_positions(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Uint32Array}
     */
    get startIndices() {
        const ret = wasm.pathbinary_startIndices(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {number}
     */
    get vertexCount() {
        const ret = wasm.pathbinary_vertexCount(this.__wbg_ptr);
        return ret >>> 0;
    }
}
if (Symbol.dispose) PathBinary.prototype[Symbol.dispose] = PathBinary.prototype.free;
exports.PathBinary = PathBinary;

class PolygonBinary {
    static __wrap(ptr) {
        const obj = Object.create(PolygonBinary.prototype);
        obj.__wbg_ptr = ptr;
        PolygonBinaryFinalization.register(obj, obj.__wbg_ptr, obj);
        return obj;
    }
    __destroy_into_raw() {
        const ptr = this.__wbg_ptr;
        this.__wbg_ptr = 0;
        PolygonBinaryFinalization.unregister(this);
        return ptr;
    }
    free() {
        const ptr = this.__destroy_into_raw();
        wasm.__wbg_polygonbinary_free(ptr, 0);
    }
    /**
     * @returns {number}
     */
    get length() {
        const ret = wasm.polygonbinary_length(this.__wbg_ptr);
        return ret >>> 0;
    }
    /**
     * @returns {Uint32Array}
     */
    get polygonIndices() {
        const ret = wasm.polygonbinary_polygonIndices(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Float64Array}
     */
    get positions() {
        const ret = wasm.polygonbinary_positions(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Uint32Array}
     */
    get primitivePolygonIndices() {
        const ret = wasm.polygonbinary_primitivePolygonIndices(this.__wbg_ptr);
        return takeObject(ret);
    }
}
if (Symbol.dispose) PolygonBinary.prototype[Symbol.dispose] = PolygonBinary.prototype.free;
exports.PolygonBinary = PolygonBinary;

/**
 * GPU-ready geometry decoded from a GeoArrow SoA column (M2 reader): interleaved positions and
 * the offset buffers deck.gl/kepler ingest directly — no WKB parse.
 */
class SoaColumn {
    static __wrap(ptr) {
        const obj = Object.create(SoaColumn.prototype);
        obj.__wbg_ptr = ptr;
        SoaColumnFinalization.register(obj, obj.__wbg_ptr, obj);
        return obj;
    }
    __destroy_into_raw() {
        const ptr = this.__wbg_ptr;
        this.__wbg_ptr = 0;
        SoaColumnFinalization.unregister(this);
        return ptr;
    }
    free() {
        const ptr = this.__destroy_into_raw();
        wasm.__wbg_soacolumn_free(ptr, 0);
    }
    /**
     * @returns {number}
     */
    get kind() {
        const ret = wasm.soacolumn_kind(this.__wbg_ptr);
        return ret;
    }
    /**
     * @returns {Uint32Array}
     */
    get polyStarts() {
        const ret = wasm.soacolumn_polyStarts(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Float64Array}
     */
    get positions() {
        const ret = wasm.soacolumn_positions(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Uint32Array}
     */
    get ringStarts() {
        const ret = wasm.soacolumn_ringStarts(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Uint32Array}
     */
    get startIndices() {
        const ret = wasm.soacolumn_startIndices(this.__wbg_ptr);
        return takeObject(ret);
    }
}
if (Symbol.dispose) SoaColumn.prototype[Symbol.dispose] = SoaColumn.prototype.free;
exports.SoaColumn = SoaColumn;

class StreamResult {
    static __wrap(ptr) {
        const obj = Object.create(StreamResult.prototype);
        obj.__wbg_ptr = ptr;
        StreamResultFinalization.register(obj, obj.__wbg_ptr, obj);
        return obj;
    }
    __destroy_into_raw() {
        const ptr = this.__wbg_ptr;
        this.__wbg_ptr = 0;
        StreamResultFinalization.unregister(this);
        return ptr;
    }
    free() {
        const ptr = this.__destroy_into_raw();
        wasm.__wbg_streamresult_free(ptr, 0);
    }
    /**
     * @returns {Uint8Array}
     */
    get attrBuffer() {
        const ret = wasm.streamresult_attrBuffer(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Float64Array}
     */
    get attrF64() {
        const ret = wasm.streamresult_attrF64(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {number}
     */
    get attrKind() {
        const ret = wasm.streamresult_attrKind(this.__wbg_ptr);
        return ret;
    }
    /**
     * @returns {Uint32Array}
     */
    get attrOffsets() {
        const ret = wasm.streamresult_attrOffsets(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {number}
     */
    get count() {
        const ret = wasm.streamresult_count(this.__wbg_ptr);
        return ret >>> 0;
    }
    /**
     * @returns {number}
     */
    get geomKind() {
        const ret = wasm.streamresult_geomKind(this.__wbg_ptr);
        return ret;
    }
    /**
     * @returns {Uint32Array}
     */
    get polygonIndices() {
        const ret = wasm.streamresult_polygonIndices(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Float64Array}
     */
    get positions() {
        const ret = wasm.streamresult_positions(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Uint32Array}
     */
    get primitivePolygonIndices() {
        const ret = wasm.streamresult_primitivePolygonIndices(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Uint32Array}
     */
    get startIndices() {
        const ret = wasm.streamresult_startIndices(this.__wbg_ptr);
        return takeObject(ret);
    }
}
if (Symbol.dispose) StreamResult.prototype[Symbol.dispose] = StreamResult.prototype.free;
exports.StreamResult = StreamResult;

class WkbColumn {
    static __wrap(ptr) {
        const obj = Object.create(WkbColumn.prototype);
        obj.__wbg_ptr = ptr;
        WkbColumnFinalization.register(obj, obj.__wbg_ptr, obj);
        return obj;
    }
    __destroy_into_raw() {
        const ptr = this.__wbg_ptr;
        this.__wbg_ptr = 0;
        WkbColumnFinalization.unregister(this);
        return ptr;
    }
    free() {
        const ptr = this.__destroy_into_raw();
        wasm.__wbg_wkbcolumn_free(ptr, 0);
    }
    /**
     * @returns {Uint8Array}
     */
    get buffer() {
        const ret = wasm.wkbcolumn_buffer(this.__wbg_ptr);
        return takeObject(ret);
    }
    /**
     * @returns {Uint32Array}
     */
    get offsets() {
        const ret = wasm.wkbcolumn_offsets(this.__wbg_ptr);
        return takeObject(ret);
    }
}
if (Symbol.dispose) WkbColumn.prototype[Symbol.dispose] = WkbColumn.prototype.free;
exports.WkbColumn = WkbColumn;

/**
 * @param {number} scale
 * @returns {number}
 */
function scale_to_zoom(scale) {
    const ret = wasm.scale_to_zoom(scale);
    return ret;
}
exports.scale_to_zoom = scale_to_zoom;

/**
 * Tier-1 + viewport bbox filter without an index.
 * @param {Float64Array} bounds
 * @param {Float64Array} vis_min
 * @param {Float64Array} vis_max
 * @param {number} min_x
 * @param {number} min_y
 * @param {number} max_x
 * @param {number} max_y
 * @param {number} scale
 * @returns {Uint32Array}
 */
function select_bbox_scale(bounds, vis_min, vis_max, min_x, min_y, max_x, max_y, scale) {
    const ptr0 = passArrayF64ToWasm0(bounds, wasm.__wbindgen_export);
    const len0 = WASM_VECTOR_LEN;
    const ptr1 = passArrayF64ToWasm0(vis_min, wasm.__wbindgen_export);
    const len1 = WASM_VECTOR_LEN;
    const ptr2 = passArrayF64ToWasm0(vis_max, wasm.__wbindgen_export);
    const len2 = WASM_VECTOR_LEN;
    const ret = wasm.select_bbox_scale(ptr0, len0, ptr1, len1, ptr2, len2, min_x, min_y, max_x, max_y, scale);
    return takeObject(ret);
}
exports.select_bbox_scale = select_bbox_scale;

function setup() {
    wasm.setup();
}
exports.setup = setup;

/**
 * Tier-1 selection without an index (range filter on the visibility columns).
 * @param {Float64Array} vis_min
 * @param {Float64Array} vis_max
 * @param {number} scale
 * @returns {Uint32Array}
 */
function tier1_select(vis_min, vis_max, scale) {
    const ptr0 = passArrayF64ToWasm0(vis_min, wasm.__wbindgen_export);
    const len0 = WASM_VECTOR_LEN;
    const ptr1 = passArrayF64ToWasm0(vis_max, wasm.__wbindgen_export);
    const len1 = WASM_VECTOR_LEN;
    const ret = wasm.tier1_select(ptr0, len0, ptr1, len1, scale);
    return takeObject(ret);
}
exports.tier1_select = tier1_select;

/**
 * PathLayer binary for the selected line rows.
 * @param {Uint8Array} wkb_buf
 * @param {Uint32Array} offsets
 * @param {Uint32Array} indices
 * @returns {PathBinary}
 */
function wkb_lines_to_path(wkb_buf, offsets, indices) {
    const ptr0 = passArray8ToWasm0(wkb_buf, wasm.__wbindgen_export);
    const len0 = WASM_VECTOR_LEN;
    const ptr1 = passArray32ToWasm0(offsets, wasm.__wbindgen_export);
    const len1 = WASM_VECTOR_LEN;
    const ptr2 = passArray32ToWasm0(indices, wasm.__wbindgen_export);
    const len2 = WASM_VECTOR_LEN;
    const ret = wasm.wkb_lines_to_path(ptr0, len0, ptr1, len1, ptr2, len2);
    return PathBinary.__wrap(ret);
}
exports.wkb_lines_to_path = wkb_lines_to_path;

/**
 * Interleaved `[x0,y0,...]` for the selected point rows (ScatterplotLayer).
 * @param {Uint8Array} wkb_buf
 * @param {Uint32Array} offsets
 * @param {Uint32Array} indices
 * @returns {Float64Array}
 */
function wkb_points_to_interleaved(wkb_buf, offsets, indices) {
    const ptr0 = passArray8ToWasm0(wkb_buf, wasm.__wbindgen_export);
    const len0 = WASM_VECTOR_LEN;
    const ptr1 = passArray32ToWasm0(offsets, wasm.__wbindgen_export);
    const len1 = WASM_VECTOR_LEN;
    const ptr2 = passArray32ToWasm0(indices, wasm.__wbindgen_export);
    const len2 = WASM_VECTOR_LEN;
    const ret = wasm.wkb_points_to_interleaved(ptr0, len0, ptr1, len1, ptr2, len2);
    return takeObject(ret);
}
exports.wkb_points_to_interleaved = wkb_points_to_interleaved;

/**
 * PolygonLayer binary for the selected polygon rows.
 * @param {Uint8Array} wkb_buf
 * @param {Uint32Array} offsets
 * @param {Uint32Array} indices
 * @returns {PolygonBinary}
 */
function wkb_polygons_to_binary(wkb_buf, offsets, indices) {
    const ptr0 = passArray8ToWasm0(wkb_buf, wasm.__wbindgen_export);
    const len0 = WASM_VECTOR_LEN;
    const ptr1 = passArray32ToWasm0(offsets, wasm.__wbindgen_export);
    const len1 = WASM_VECTOR_LEN;
    const ptr2 = passArray32ToWasm0(indices, wasm.__wbindgen_export);
    const len2 = WASM_VECTOR_LEN;
    const ret = wasm.wkb_polygons_to_binary(ptr0, len0, ptr1, len1, ptr2, len2);
    return PolygonBinary.__wrap(ret);
}
exports.wkb_polygons_to_binary = wkb_polygons_to_binary;

/**
 * @param {number} zoom
 * @returns {number}
 */
function zoom_to_scale(zoom) {
    const ret = wasm.zoom_to_scale(zoom);
    return ret;
}
exports.zoom_to_scale = zoom_to_scale;
function __wbg_get_imports() {
    const import0 = {
        __proto__: null,
        __wbg___wbindgen_string_get_b0ca35b86a603356: function(arg0, arg1) {
            const obj = getObject(arg1);
            const ret = typeof(obj) === 'string' ? obj : undefined;
            var ptr1 = isLikeNone(ret) ? 0 : passStringToWasm0(ret, wasm.__wbindgen_export, wasm.__wbindgen_export2);
            var len1 = WASM_VECTOR_LEN;
            getDataViewMemory0().setInt32(arg0 + 4 * 1, len1, true);
            getDataViewMemory0().setInt32(arg0 + 4 * 0, ptr1, true);
        },
        __wbg___wbindgen_throw_344f42d3211c4765: function(arg0, arg1) {
            throw new Error(getStringFromWasm0(arg0, arg1));
        },
        __wbg_new_from_slice_7568ba55b4a7e81f: function(arg0, arg1) {
            const ret = new Uint32Array(getArrayU32FromWasm0(arg0, arg1));
            return addHeapObject(ret);
        },
        __wbg_new_from_slice_77cdfb7977362f3c: function(arg0, arg1) {
            const ret = new Uint8Array(getArrayU8FromWasm0(arg0, arg1));
            return addHeapObject(ret);
        },
        __wbg_new_from_slice_7e254b47c77fb8cc: function(arg0, arg1) {
            const ret = new Float64Array(getArrayF64FromWasm0(arg0, arg1));
            return addHeapObject(ret);
        },
        __wbg_new_with_length_112583d83d0cb73c: function(arg0) {
            const ret = new Float64Array(arg0 >>> 0);
            return addHeapObject(ret);
        },
        __wbindgen_cast_0000000000000001: function(arg0, arg1) {
            // Cast intrinsic for `Ref(String) -> Externref`.
            const ret = getStringFromWasm0(arg0, arg1);
            return addHeapObject(ret);
        },
        __wbindgen_object_clone_ref: function(arg0) {
            const ret = getObject(arg0);
            return addHeapObject(ret);
        },
        __wbindgen_object_drop_ref: function(arg0) {
            takeObject(arg0);
        },
    };
    return {
        __proto__: null,
        "./gplod_core_bg.js": import0,
    };
}

const GpLodFileFinalization = (typeof FinalizationRegistry === 'undefined')
    ? { register: () => {}, unregister: () => {} }
    : new FinalizationRegistry(ptr => wasm.__wbg_gplodfile_free(ptr, 1));
const GpLodIndexFinalization = (typeof FinalizationRegistry === 'undefined')
    ? { register: () => {}, unregister: () => {} }
    : new FinalizationRegistry(ptr => wasm.__wbg_gplodindex_free(ptr, 1));
const GpLodPlanFinalization = (typeof FinalizationRegistry === 'undefined')
    ? { register: () => {}, unregister: () => {} }
    : new FinalizationRegistry(ptr => wasm.__wbg_gplodplan_free(ptr, 1));
const PathBinaryFinalization = (typeof FinalizationRegistry === 'undefined')
    ? { register: () => {}, unregister: () => {} }
    : new FinalizationRegistry(ptr => wasm.__wbg_pathbinary_free(ptr, 1));
const PolygonBinaryFinalization = (typeof FinalizationRegistry === 'undefined')
    ? { register: () => {}, unregister: () => {} }
    : new FinalizationRegistry(ptr => wasm.__wbg_polygonbinary_free(ptr, 1));
const SoaColumnFinalization = (typeof FinalizationRegistry === 'undefined')
    ? { register: () => {}, unregister: () => {} }
    : new FinalizationRegistry(ptr => wasm.__wbg_soacolumn_free(ptr, 1));
const StreamResultFinalization = (typeof FinalizationRegistry === 'undefined')
    ? { register: () => {}, unregister: () => {} }
    : new FinalizationRegistry(ptr => wasm.__wbg_streamresult_free(ptr, 1));
const WkbColumnFinalization = (typeof FinalizationRegistry === 'undefined')
    ? { register: () => {}, unregister: () => {} }
    : new FinalizationRegistry(ptr => wasm.__wbg_wkbcolumn_free(ptr, 1));

function addHeapObject(obj) {
    if (heap_next === heap.length) heap.push(heap.length + 1);
    const idx = heap_next;
    heap_next = heap[idx];

    heap[idx] = obj;
    return idx;
}

function dropObject(idx) {
    if (idx < 1028) return;
    heap[idx] = heap_next;
    heap_next = idx;
}

function getArrayF64FromWasm0(ptr, len) {
    ptr = ptr >>> 0;
    return getFloat64ArrayMemory0().subarray(ptr / 8, ptr / 8 + len);
}

function getArrayU32FromWasm0(ptr, len) {
    ptr = ptr >>> 0;
    return getUint32ArrayMemory0().subarray(ptr / 4, ptr / 4 + len);
}

function getArrayU8FromWasm0(ptr, len) {
    ptr = ptr >>> 0;
    return getUint8ArrayMemory0().subarray(ptr / 1, ptr / 1 + len);
}

let cachedDataViewMemory0 = null;
function getDataViewMemory0() {
    if (cachedDataViewMemory0 === null || cachedDataViewMemory0.buffer.detached === true || (cachedDataViewMemory0.buffer.detached === undefined && cachedDataViewMemory0.buffer !== wasm.memory.buffer)) {
        cachedDataViewMemory0 = new DataView(wasm.memory.buffer);
    }
    return cachedDataViewMemory0;
}

let cachedFloat64ArrayMemory0 = null;
function getFloat64ArrayMemory0() {
    if (cachedFloat64ArrayMemory0 === null || cachedFloat64ArrayMemory0.byteLength === 0) {
        cachedFloat64ArrayMemory0 = new Float64Array(wasm.memory.buffer);
    }
    return cachedFloat64ArrayMemory0;
}

function getStringFromWasm0(ptr, len) {
    return decodeText(ptr >>> 0, len);
}

let cachedUint32ArrayMemory0 = null;
function getUint32ArrayMemory0() {
    if (cachedUint32ArrayMemory0 === null || cachedUint32ArrayMemory0.byteLength === 0) {
        cachedUint32ArrayMemory0 = new Uint32Array(wasm.memory.buffer);
    }
    return cachedUint32ArrayMemory0;
}

let cachedUint8ArrayMemory0 = null;
function getUint8ArrayMemory0() {
    if (cachedUint8ArrayMemory0 === null || cachedUint8ArrayMemory0.byteLength === 0) {
        cachedUint8ArrayMemory0 = new Uint8Array(wasm.memory.buffer);
    }
    return cachedUint8ArrayMemory0;
}

function getObject(idx) { return heap[idx]; }

let heap = new Array(1024).fill(undefined);
heap.push(undefined, null, true, false);

let heap_next = heap.length;

function isLikeNone(x) {
    return x === undefined || x === null;
}

function passArray32ToWasm0(arg, malloc) {
    const ptr = malloc(arg.length * 4, 4) >>> 0;
    getUint32ArrayMemory0().set(arg, ptr / 4);
    WASM_VECTOR_LEN = arg.length;
    return ptr;
}

function passArray8ToWasm0(arg, malloc) {
    const ptr = malloc(arg.length * 1, 1) >>> 0;
    getUint8ArrayMemory0().set(arg, ptr / 1);
    WASM_VECTOR_LEN = arg.length;
    return ptr;
}

function passArrayF64ToWasm0(arg, malloc) {
    const ptr = malloc(arg.length * 8, 8) >>> 0;
    getFloat64ArrayMemory0().set(arg, ptr / 8);
    WASM_VECTOR_LEN = arg.length;
    return ptr;
}

function passArrayJsValueToWasm0(array, malloc) {
    const ptr = malloc(array.length * 4, 4) >>> 0;
    const mem = getDataViewMemory0();
    for (let i = 0; i < array.length; i++) {
        mem.setUint32(ptr + 4 * i, addHeapObject(array[i]), true);
    }
    WASM_VECTOR_LEN = array.length;
    return ptr;
}

function passStringToWasm0(arg, malloc, realloc) {
    if (realloc === undefined) {
        const buf = cachedTextEncoder.encode(arg);
        const ptr = malloc(buf.length, 1) >>> 0;
        getUint8ArrayMemory0().subarray(ptr, ptr + buf.length).set(buf);
        WASM_VECTOR_LEN = buf.length;
        return ptr;
    }

    let len = arg.length;
    let ptr = malloc(len, 1) >>> 0;

    const mem = getUint8ArrayMemory0();

    let offset = 0;

    for (; offset < len; offset++) {
        const code = arg.charCodeAt(offset);
        if (code > 0x7F) break;
        mem[ptr + offset] = code;
    }
    if (offset !== len) {
        if (offset !== 0) {
            arg = arg.slice(offset);
        }
        ptr = realloc(ptr, len, len = offset + arg.length * 3, 1) >>> 0;
        const view = getUint8ArrayMemory0().subarray(ptr + offset, ptr + len);
        const ret = cachedTextEncoder.encodeInto(arg, view);

        offset += ret.written;
        ptr = realloc(ptr, len, offset, 1) >>> 0;
    }

    WASM_VECTOR_LEN = offset;
    return ptr;
}

function takeObject(idx) {
    const ret = getObject(idx);
    dropObject(idx);
    return ret;
}

let cachedTextDecoder = new TextDecoder('utf-8', { ignoreBOM: true, fatal: true });
cachedTextDecoder.decode();
function decodeText(ptr, len) {
    return cachedTextDecoder.decode(getUint8ArrayMemory0().subarray(ptr, ptr + len));
}

const cachedTextEncoder = new TextEncoder();

if (!('encodeInto' in cachedTextEncoder)) {
    cachedTextEncoder.encodeInto = function (arg, view) {
        const buf = cachedTextEncoder.encode(arg);
        view.set(buf);
        return {
            read: arg.length,
            written: buf.length
        };
    };
}

let WASM_VECTOR_LEN = 0;

const wasmPath = `${__dirname}/gplod_core_bg.wasm`;
const wasmBytes = require('fs').readFileSync(wasmPath);
const wasmModule = new WebAssembly.Module(wasmBytes);
let wasmInstance = new WebAssembly.Instance(wasmModule, __wbg_get_imports());
let wasm = wasmInstance.exports;
