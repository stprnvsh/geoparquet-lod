// geoparquet-lod-loader — full-WASM GeoParquet-LOD reader for deck.gl / kepler.gl / MapLibre.
//
// The WASM core (Rust) does parquet decode, baked rtree_scale descent, scale selection,
// and WKB->GPU-binary transcode.  This JS layer wires it to fetch + the render targets.
import initWasm, * as core from "../crate/pkg-web/gplod_core.js";

let _ready = null;

/** Initialise the WASM module once.  `wasmInput` is optional (bundlers auto-resolve). */
export async function init(wasmInput) {
  if (!_ready) {
    const arg = wasmInput !== undefined ? { module_or_path: wasmInput } : undefined;
    _ready = initWasm(arg).then(() => core);
  }
  return _ready;
}

export { core };

const WMTS0 = 559082264.0287178; // Web-Mercator scale denom at zoom 0
export const zoomToScale = (z) => WMTS0 / 2 ** z;
export const scaleToZoom = (s) => Math.log2(WMTS0 / s);

function sniffGeometryType(buffer, offsets) {
  if (!offsets || offsets.length < 2 || offsets[1] - offsets[0] < 5) return "line";
  const o = offsets[0];
  const le = buffer[o] === 1;
  const t = new DataView(buffer.buffer, buffer.byteOffset + o + 1, 4).getUint32(0, le);
  const base = (t & 0x7fffffff) % 1000;
  if (base === 1 || base === 4) return "point";   // Point / MultiPoint
  if (base === 3 || base === 6) return "polygon";  // Polygon / MultiPolygon
  return "line";                                   // LineString / MultiLineString
}

/**
 * A loaded GeoParquet-LOD source.  All heavy work happens in WASM; this object
 * caches the parsed file, the baked index, and decoded columns.
 */
export class GPLODSource {
  constructor(file, index, geoLod, geo) {
    this.file = file;
    this.index = index;
    this.geoLod = geoLod;
    this.geo = geo;
    this.primary = geoLod.primary_column;
    this.numRows = file.numRows;
    this._wkbCache = new Map();
    this._soaCache = new Map();
    this._attrCache = new Map();
    this._bounds = null;
    this._geomType = null;
    this._visMin = null;
    this._visMax = null;
  }

  static async fromBytes(bytes) {
    await init();
    const file = new core.GpLodFile(bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes));
    const geoLod = JSON.parse(file.geoLod);
    let geo = {};
    try { geo = JSON.parse(file.geo || "{}"); } catch {}
    const payload = file.rtreeScalePayload();
    const index = payload ? new core.GpLodIndex(payload) : null;
    return new GPLODSource(file, index, geoLod, geo);
  }

  static async fromUrl(url, { signal } = {}) {
    const res = await fetch(url, { signal });
    if (!res.ok) throw new Error(`fetch ${url}: ${res.status}`);
    return GPLODSource.fromBytes(new Uint8Array(await res.arrayBuffer()));
  }

  // ── metadata helpers ───────────────────────────────────────────────
  get bboxColumn() {
    try {
      return this.geo.columns[this.primary].covering.bbox.xmin[0];
    } catch {
      return "bbox";
    }
  }

  /** Full data extent [minx, miny, maxx, maxy] (from the covering column, decoded in WASM). */
  bounds() {
    if (this._bounds) return this._bounds;
    const flat = this.file.readBbox(this.bboxColumn);
    let mnx = Infinity, mny = Infinity, mxx = -Infinity, mxy = -Infinity;
    for (let i = 0; i < flat.length; i += 4) {
      if (flat[i] < mnx) mnx = flat[i];
      if (flat[i + 1] < mny) mny = flat[i + 1];
      if (flat[i + 2] > mxx) mxx = flat[i + 2];
      if (flat[i + 3] > mxy) mxy = flat[i + 3];
    }
    this._bounds = [mnx, mny, mxx, mxy];
    return this._bounds;
  }

  geomColumnForScale(scale) {
    for (const g of this.geoLod.geometric_levels || []) {
      const r = g.applicable_range;
      if (r.min_scale <= scale && scale < r.max_scale) return g.column;
    }
    return this.primary;
  }

  _wkbColumn(name) {
    let c = this._wkbCache.get(name);
    if (!c) {
      const col = this.file.readWkb(name);
      c = { buffer: col.buffer, offsets: col.offsets };
      this._wkbCache.set(name, c);
    }
    return c;
  }

  /** The GeoArrow struct-of-arrays column for a scale's LOD geometry, or null (M2). */
  soaColumnForScale(scale) {
    const geomCol = this.geomColumnForScale(scale);
    const soa = (this.geoLod.gpu && this.geoLod.gpu.soa) || [];
    const m = soa.find((d) => d.source_column === geomCol);
    return m ? m.column : null;
  }

  // Decode a SoA column straight to GPU binary in WASM (no WKB parse), whole-column + cached.
  _soaColumn(name) {
    let c = this._soaCache.get(name);
    if (!c) {
      const col = this.file.readSoa(name);
      c = { positions: col.positions, startIndices: col.startIndices,
            ringStarts: col.ringStarts, polyStarts: col.polyStarts, kind: col.kind };
      this._soaCache.set(name, c);
    }
    return c;
  }

  // Slice the whole-column SoA GPU binary down to the selected rows (re-basing offsets).
  _selectSoa(soa, rows, gt) {
    const P = soa.positions, S = soa.startIndices;
    if (gt === "point") {
      const positions = new Float64Array(rows.length * 2);
      for (let i = 0; i < rows.length; i++) { positions[i * 2] = P[rows[i] * 2]; positions[i * 2 + 1] = P[rows[i] * 2 + 1]; }
      return { type: "point", positions };
    }
    // line: copy each feature's vertex run, rebuild startIndices
    let total = 0;
    for (const r of rows) total += S[r + 1] - S[r];
    const positions = new Float64Array(total * 2);
    const startIndices = new Uint32Array(rows.length + 1);
    let o = 0;
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      const a = S[r] * 2, b = S[r + 1] * 2;
      positions.set(P.subarray(a, b), o);
      o += b - a;
      startIndices[i + 1] = o / 2;
    }
    return { type: "line", positions, startIndices, length: rows.length };
  }

  get geometryType() {
    if (!this._geomType) {
      const c = this._wkbColumn(this.primary);
      this._geomType = sniffGeometryType(c.buffer, c.offsets);
    }
    return this._geomType;
  }

  // ── selection ──────────────────────────────────────────────────────
  /** Row indices visible at the given scale/zoom within the viewport (fused descent). */
  selectRows({ bbox, zoom, scale } = {}) {
    const s = scale != null ? scale : zoomToScale(zoom ?? 0);
    const [minx, miny, maxx, maxy] = bbox || this.bounds();
    if (this.index) return this.index.query(minx, miny, maxx, maxy, s);
    // No baked index -> Tier-1 + bbox filter on the visibility/covering columns.
    if (!this._visMin) {
      const vc = this.geoLod.selection_levels?.[0]?.visibility_columns || { min: "vis_min_scale", max: "vis_max_scale" };
      this._visMin = this.file.readF64(vc.min);
      this._visMax = this.file.readF64(vc.max);
    }
    const flat = this.file.readBbox(this.bboxColumn);
    return core.select_bbox_scale(flat, this._visMin, this._visMax, minx, miny, maxx, maxy, s);
  }

  /**
   * Query the source and produce GPU-ready binary for the chosen geometry LOD column.
   * Returns { count, rows, scale, zoom, geomColumn, geometryType, binary, attributes }.
   */
  query({ bbox, zoom, scale, attributes = [], gpu = true } = {}) {
    const s = scale != null ? scale : zoomToScale(zoom ?? 0);
    const rows = this.selectRows({ bbox, scale: s });
    const col = this.geomColumnForScale(s);
    const gt = this.geometryType;

    // GPU-direct path: if a struct-of-arrays column exists for this LOD, decode it straight to
    // deck.gl/kepler binary in WASM (no WKB parse). Polygons still take the WKB path for now.
    const soaCol = gpu && gt !== "polygon" ? this.soaColumnForScale(s) : null;
    if (soaCol) {
      const binary = this._selectSoa(this._soaColumn(soaCol), rows, gt);
      const attrs = {};
      for (const name of attributes) attrs[name] = this._gatherAttribute(name, rows);
      return { count: rows.length, rows, scale: s, zoom: scaleToZoom(s),
               geomColumn: soaCol, geometryType: gt, binary, attributes: attrs, gpuDirect: true };
    }

    const wkb = this._wkbColumn(col);
    let binary;
    if (gt === "point") {
      const positions = core.wkb_points_to_interleaved(wkb.buffer, wkb.offsets, rows);
      binary = { type: "point", positions };
    } else if (gt === "polygon") {
      const pb = core.wkb_polygons_to_binary(wkb.buffer, wkb.offsets, rows);
      binary = {
        type: "polygon",
        positions: pb.positions,
        polygonIndices: pb.polygonIndices,
        primitivePolygonIndices: pb.primitivePolygonIndices,
        length: pb.length,
      };
    } else {
      const pb = core.wkb_lines_to_path(wkb.buffer, wkb.offsets, rows);
      binary = { type: "line", positions: pb.positions, startIndices: pb.startIndices, length: pb.length };
    }

    const attrs = {};
    for (const name of attributes) attrs[name] = this._gatherAttribute(name, rows);

    return {
      count: rows.length,
      rows,
      scale: s,
      zoom: scaleToZoom(s),
      geomColumn: col,
      geometryType: gt,
      binary,
      attributes: attrs,
      gpuDirect: false,
    };
  }

  // Whole-column attribute, decoded ONCE and cached (numeric Float64Array, or a decoded string
  // array). Without this, every viewport query re-decodes the entire column from Parquet.
  _attrColumn(name) {
    if (this._attrCache.has(name)) return this._attrCache.get(name);
    let c = null;
    try {
      c = { kind: "f64", data: this.file.readF64(name) };
    } catch {}
    if (!c) {
      try {
        const u = this.file.readUtf8(name);
        const dec = new TextDecoder();
        const n = u.offsets.length - 1;
        const strings = new Array(n);
        for (let i = 0; i < n; i++) strings[i] = dec.decode(u.buffer.subarray(u.offsets[i], u.offsets[i + 1]));
        c = { kind: "utf8", strings };
      } catch {}
    }
    this._attrCache.set(name, c);
    return c;
  }

  _gatherAttribute(name, rows) {
    const col = this._attrColumn(name);
    if (!col) return new Array(rows.length).fill(null); // absent -> aligned nulls (index parity)
    if (col.kind === "f64") {
      const out = new Float64Array(rows.length);
      for (let i = 0; i < rows.length; i++) out[i] = col.data[rows[i]];
      return out;
    }
    const out = new Array(rows.length);
    for (let i = 0; i < rows.length; i++) out[i] = col.strings[rows[i]];
    return out;
  }

  /** Release WASM memory held by this source (file, index, decoded-column cache). */
  free() {
    try { this.index?.free(); } catch {}
    try { this.file?.free(); } catch {}
    this._wkbCache.clear();
    this._soaCache.clear();
    this._attrCache.clear();
    this._bounds = this._visMin = this._visMax = null;
  }
}

export default GPLODSource;
