// Byte-range streaming source: bootstrap from a tail fetch, prune row groups by
// viewport + scale using footer statistics, fetch only the surviving row-group spans,
// and decode + select them in WASM — never holding the whole file.

import { init, core, zoomToScale, scaleToZoom } from "./index.js";

function concat(buffers) {
  let total = 0;
  for (const b of buffers) total += b.length;
  const out = new Uint8Array(total);
  let o = 0;
  for (const b of buffers) { out.set(b, o); o += b.length; }
  return out;
}

/** Default HTTP byte-range fetcher: ranged(start, end) -> bytes[start, end). */
function httpRanger(url, headers = {}) {
  return async (start, end) => {
    const resp = await fetch(url, { headers: { ...headers, Range: `bytes=${start}-${end - 1}` } });
    if (!resp.ok && resp.status !== 206) throw new Error(`range ${start}-${end}: ${resp.status}`);
    return new Uint8Array(await resp.arrayBuffer());
  };
}

export class GPLODStreamSource {
  constructor(plan, ranged, size) {
    this.plan = plan;
    this.ranged = ranged;
    this.size = size;
    this.geoLod = JSON.parse(plan.geoLod);
    this.geo = (() => { try { return JSON.parse(plan.geo || "{}"); } catch { return {}; } })();
    this.numRowGroups = plan.numRowGroups;
    this.numRows = plan.numRows;
    this._bounds = null;
  }

  /** Full data extent [minx, miny, maxx, maxy] from the union of row-group bbox stats. */
  bounds() {
    if (this._bounds) return this._bounds;
    let mnx = Infinity, mny = Infinity, mxx = -Infinity, mxy = -Infinity, any = false;
    for (let i = 0; i < this.numRowGroups; i++) {
      const b = this.plan.rowGroupBbox(i);
      if (b.length === 4) {
        any = true;
        mnx = Math.min(mnx, b[0]); mny = Math.min(mny, b[1]);
        mxx = Math.max(mxx, b[2]); mxy = Math.max(mxy, b[3]);
      }
    }
    this._bounds = any ? [mnx, mny, mxx, mxy] : null;
    return this._bounds;
  }

  /** Open from an explicit ranged fetcher + size (used by Node / custom transports).
   *  `tail8` (the file's last 8 bytes) may be supplied to skip a redundant fetch. */
  static async open({ ranged, size, tail8 }) {
    await init();
    const last8 = tail8 || (await ranged(size - 8, size));
    const footerLen = new DataView(last8.buffer, last8.byteOffset, 8).getInt32(0, true);
    const footerStart = size - 8 - footerLen;
    const tail = await ranged(footerStart, size);
    const plan = new core.GpLodPlan(tail, size);
    return new GPLODStreamSource(plan, ranged, size);
  }

  /** Open from a URL over HTTP byte-range requests (cloud-native path).
   *  Uses only explicit ranges (suffix `bytes=-N` is mishandled by some static servers,
   *  e.g. Vite dev), discovering the size from any range request's Content-Range total. */
  static async fromUrl(url, { headers } = {}) {
    const ranged = httpRanger(url, headers);
    const probe = await fetch(url, { headers: { ...headers, Range: "bytes=0-0" } });
    const cr = probe.headers.get("content-range") || "";
    const m = cr.match(/\/(\d+)\s*$/);
    const size = m ? parseInt(m[1], 10) : parseInt(probe.headers.get("content-length") || "0", 10);
    if (!size) throw new Error("cannot determine file size (no Content-Range / Content-Length)");
    return GPLODStreamSource.open({ ranged, size });
  }

  geomColumnForScale(scale) {
    for (const g of this.geoLod.geometric_levels || []) {
      const r = g.applicable_range;
      if (r.min_scale <= scale && scale < r.max_scale) return g.column;
    }
    return this.geoLod.primary_column;
  }

  /** Release the WASM footer/plan held by this streaming source. */
  free() {
    try { this.plan?.free(); } catch {}
  }

  /** Row-group indices that could contribute at this viewport + scale (footer-stat pruning). */
  pruneRowGroups(bbox, scale) {
    const [qx0, qy0, qx1, qy1] = bbox;
    const keep = [];
    for (let i = 0; i < this.numRowGroups; i++) {
      const bb = this.plan.rowGroupBbox(i);
      const sc = this.plan.rowGroupScale(i);
      const spatial = bb.length === 0 || !(bb[2] < qx0 || bb[0] > qx1 || bb[3] < qy0 || bb[1] > qy1);
      const scaleOk = sc.length === 0 || (sc[0] <= scale && scale < sc[1]);
      if (spatial && scaleOk) keep.push(i);
    }
    return keep;
  }

  /**
   * Stream a viewport + zoom query.  Fetches only the **columns it needs** (the chosen
   * geometry-LOD column + bbox + visibility + the requested attribute) for the surviving
   * row groups — not the whole file, not whole row-group spans.  Returns
   *   { count, geomColumn, binary, attributes, rowGroupsFetched, rowGroupsTotal, bytesFetched, columnsFetched }
   */
  async query({ bbox, zoom, scale, attribute, attributes, gpu = true } = {}) {
    attribute = attribute || (attributes && attributes[0]) || undefined;
    const s = scale != null ? scale : zoomToScale(zoom ?? 0);
    const rgs = this.pruneRowGroups(bbox, s);
    const lodCol = this.geomColumnForScale(s);
    // Coarse "overview" levels store geometry for only a few important classes (empty elsewhere),
    // so a continental view fetches + decodes far less.  Surface which classes when one is active.
    const lodLevel = (this.geoLod.geometric_levels || []).find((g) => g.column === lodCol);
    const overviewClasses = lodLevel && lodLevel.overview ? lodLevel.overview.classes : null;
    // GPU-direct streaming: when `gpu` and a struct-of-arrays column exists for this LOD geometry
    // (line/point), project + decode IT instead of WKB — same viewport pruning + byte-range fetch,
    // no WKB parse.  `gpu:false` forces the WKB (CPU transcode) path even when SoA is present.
    const soa = gpu ? (this.geoLod.gpu && this.geoLod.gpu.soa || []).find((d) => d.source_column === lodCol) : null;
    const useSoa = soa && [0, 1, 4, 5].includes(soa.geometry_type); // point/line/multi (not polygon)
    const col = useSoa ? soa.column : lodCol;

    // The exact columns WASM will project (must match streamQuery's projection).
    const names = [col, this.plan.bboxColumn, this.plan.visMinColumn, this.plan.visMaxColumn];
    if (attribute) names.push(attribute);

    // Gather the byte ranges of just those column chunks across the surviving row groups.
    const ranges = [];
    for (const i of rgs) {
      const r = this.plan.columnRanges(i, names); // [start,len, start,len, ...]
      for (let k = 0; k < r.length; k += 2) ranges.push([r[k], r[k] + r[k + 1]]);
    }
    // Coalesce ranges that are adjacent / within a small gap into one request.
    ranges.sort((a, b) => a[0] - b[0]);
    const GAP = 8192;
    const merged = [];
    for (const rg of ranges) {
      const last = merged[merged.length - 1];
      if (last && rg[0] <= last[1] + GAP) last[1] = Math.max(last[1], rg[1]);
      else merged.push([rg[0], rg[1]]);
    }

    const segOffsets = new Float64Array(merged.length);
    const segLens = new Uint32Array(merged.length);
    const buffers = [];
    let bytesFetched = 0;
    for (let k = 0; k < merged.length; k++) {
      const [a, b] = merged[k];
      const bytes = await this.ranged(a, b);
      buffers.push(bytes);
      segOffsets[k] = a;
      segLens[k] = bytes.length;
      bytesFetched += bytes.length;
    }
    const segBytes = concat(buffers);

    const res = this.plan.streamQuery(
      segOffsets, segLens, segBytes, Uint32Array.from(rgs),
      col, attribute || undefined, bbox[0], bbox[1], bbox[2], bbox[3], s
    );

    let binary;
    if (res.geomKind === 1) binary = { type: "point", positions: res.positions };
    else if (res.geomKind === 2)
      binary = { type: "polygon", positions: res.positions, polygonIndices: res.polygonIndices, primitivePolygonIndices: res.primitivePolygonIndices, length: res.count };
    else binary = { type: "line", positions: res.positions, startIndices: res.startIndices, length: res.count };

    const attrOut = {};
    if (attribute) {
      if (res.attrKind === 2) {
        attrOut[attribute] = res.attrF64; // numeric
      } else {
        const buf = res.attrBuffer, offs = res.attrOffsets, dec = new TextDecoder();
        const arr = new Array(res.count);
        for (let i = 0; i < res.count; i++) arr[i] = dec.decode(buf.subarray(offs[i], offs[i + 1]));
        attrOut[attribute] = arr;
      }
    }

    return {
      count: res.count, scale: s, zoom: scaleToZoom(s),
      geomColumn: col, geometryType: binary.type, binary, attributes: attrOut, gpuDirect: !!useSoa,
      overview: overviewClasses,
      rowGroupsFetched: rgs.length, rowGroupsTotal: this.numRowGroups,
      bytesFetched, requests: merged.length, columnsFetched: names,
    };
  }
}
