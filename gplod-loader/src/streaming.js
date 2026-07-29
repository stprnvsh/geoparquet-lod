// Byte-range streaming source: bootstrap from a tail fetch, prune row groups by
// viewport + scale using footer statistics (or the embedded tile_pyramid directory),
// fetch only the surviving column chunks — in parallel, through an LRU byte cache —
// and decode + select them in WASM.  Never holds the whole file.

import { init, core, zoomToScale, scaleToZoom } from "./index.js";

/** Default HTTP byte-range fetcher: ranged(start, end, signal) -> bytes[start, end). */
function httpRanger(url, headers = {}) {
  return async (start, end, signal) => {
    const resp = await fetch(url, { headers: { ...headers, Range: `bytes=${start}-${end - 1}` }, signal });
    if (!resp.ok && resp.status !== 206) throw new Error(`range ${start}-${end}: ${resp.status}`);
    const bytes = new Uint8Array(await resp.arrayBuffer());
    // A 200 with a full body means the server ignored `Range` — every "range" request would
    // silently download the whole file.  Fail loudly instead.
    if (resp.status === 200 && bytes.length !== end - start)
      throw new Error(`server ignored Range request (status 200, got ${bytes.length} bytes for ${end - start}) — serve this file from a host that honours Range (S3, nginx, a CDN)`);
    return bytes;
  };
}

function throwIfAborted(signal) {
  if (signal && signal.aborted) {
    throw signal.reason instanceof Error
      ? signal.reason
      : new DOMException("The operation was aborted.", "AbortError");
  }
}

/** Run `fn(item)` over items with at most `limit` in flight; rejects on first error. */
async function mapLimit(items, limit, fn, signal) {
  const n = Math.max(1, Math.min(limit, items.length));
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      throwIfAborted(signal);
      const i = next++;
      await fn(items[i], i);
    }
  };
  await Promise.all(Array.from({ length: n }, worker));
}

// Byte-budget LRU keyed by absolute byte range ("start:end") — pans/zooms revisit the same
// column chunks, so repeat viewport queries are served from memory instead of the network.
class ByteLRU {
  constructor(maxBytes) {
    this.maxBytes = maxBytes;
    this.bytes = 0;
    this._m = new Map(); // insertion order = LRU
  }
  get(key) {
    const v = this._m.get(key);
    if (v) { this._m.delete(key); this._m.set(key, v); } // touch
    return v;
  }
  set(key, bytes) {
    if (this.maxBytes <= 0 || bytes.length > this.maxBytes) return;
    const old = this._m.get(key);
    if (old) { this._m.delete(key); this.bytes -= old.length; }
    this._m.set(key, bytes);
    this.bytes += bytes.length;
    while (this.bytes > this.maxBytes) {
      const k = this._m.keys().next().value;
      this.bytes -= this._m.get(k).length;
      this._m.delete(k);
    }
  }
}

// ── tile_pyramid blob (GPLD kind 18, M4) ────────────────────────────────────
// Payload: n_row_groups u32, n_entries u32, minzoom i32, maxzoom i32, then per entry
// z u8, x u32, y u32, count u16, count × u32 row-group indices (all little-endian, packed).
function parseTilePyramid(blob) {
  if (blob.length < 32 || String.fromCharCode(blob[0], blob[1], blob[2], blob[3]) !== "GPLD")
    throw new Error("tile_pyramid: not a GPLD blob");
  const dv = new DataView(blob.buffer, blob.byteOffset, blob.byteLength);
  const version = dv.getUint16(4, true), kind = dv.getUint16(6, true);
  if (version !== 1 || kind !== 18) throw new Error(`tile_pyramid: unexpected header v${version}/kind${kind}`);
  let off = 16; // GPLD header
  const nEntries = dv.getUint32(off + 4, true);
  const minzoom = dv.getInt32(off + 8, true);
  const maxzoom = dv.getInt32(off + 12, true);
  off += 16;
  const map = new Map();
  for (let e = 0; e < nEntries; e++) {
    const z = dv.getUint8(off), x = dv.getUint32(off + 1, true), y = dv.getUint32(off + 5, true);
    const cnt = dv.getUint16(off + 9, true);
    off += 11;
    const ids = new Uint32Array(cnt);
    for (let i = 0; i < cnt; i++) ids[i] = dv.getUint32(off + i * 4, true); // unaligned-safe
    map.set(`${z}/${x}/${y}`, ids);
    off += cnt * 4;
  }
  return { map, minzoom, maxzoom };
}

const _clampLat = (lat) => Math.max(Math.min(lat, 85.0511), -85.0511);
const _tileX = (lon, z) => Math.floor(((lon + 180) / 360) * 2 ** z);
const _tileY = (lat, z) => {
  const r = (_clampLat(lat) * Math.PI) / 180;
  return Math.floor(((1 - Math.asinh(Math.tan(r)) / Math.PI) / 2) * 2 ** z);
};

/** XYZ tiles covering `bbox` at integer zoom `z` (clamped to the world). */
function coveringTiles(bbox, z) {
  const n = 2 ** z;
  const clamp = (v) => Math.max(0, Math.min(n - 1, v));
  const x0 = clamp(_tileX(bbox[0], z)), x1 = clamp(_tileX(bbox[2], z));
  const y0 = clamp(_tileY(bbox[3], z)), y1 = clamp(_tileY(bbox[1], z)); // y grows southward
  const out = [];
  for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) out.push([x, y]);
  return out;
}

export class GPLODStreamSource {
  /** opts: { footerStart, concurrency = 6, cacheBytes = 256 MiB } */
  constructor(plan, ranged, size, opts = {}) {
    this.plan = plan;
    this.ranged = ranged;
    this.size = size;
    this.footerStart = opts.footerStart ?? null;
    this.concurrency = opts.concurrency ?? 6;
    this.geoLod = JSON.parse(plan.geoLod);
    this.geo = (() => { try { return JSON.parse(plan.geo || "{}"); } catch { return {}; } })();
    this.numRowGroups = plan.numRowGroups;
    this.numRows = plan.numRows;
    this._bounds = null;
    this._cache = new ByteLRU(opts.cacheBytes ?? 256 * 1024 * 1024);
    this._tilesPromise = null; // lazy tile_pyramid directory
    this._tilesBroken = false;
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
   *  `tail8` (the file's last 8 bytes) may be supplied to skip a redundant fetch.
   *  Extra opts: { signal, concurrency, cacheBytes }. */
  static async open({ ranged, size, tail8, signal, ...opts }) {
    await init();
    throwIfAborted(signal);
    const last8 = tail8 || (await ranged(size - 8, size, signal));
    const footerLen = new DataView(last8.buffer, last8.byteOffset, 8).getInt32(0, true);
    const footerStart = size - 8 - footerLen;
    const tail = await ranged(footerStart, size, signal);
    const plan = new core.GpLodPlan(tail, size);
    return new GPLODStreamSource(plan, ranged, size, { ...opts, footerStart });
  }

  /** Open from a URL over HTTP byte-range requests (cloud-native path).
   *  Uses only explicit ranges (suffix `bytes=-N` is mishandled by some static servers,
   *  e.g. Vite dev), discovering the size from any range request's Content-Range total. */
  static async fromUrl(url, { headers, signal, ...opts } = {}) {
    const ranged = httpRanger(url, headers);
    const probe = await fetch(url, { headers: { ...headers, Range: "bytes=0-0" }, signal });
    const cr = probe.headers.get("content-range") || "";
    const m = cr.match(/\/(\d+)\s*$/);
    const size = m ? parseInt(m[1], 10) : parseInt(probe.headers.get("content-length") || "0", 10);
    if (!size) throw new Error("cannot determine file size (no Content-Range / Content-Length)");
    return GPLODStreamSource.open({ ranged, size, signal, ...opts });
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
    this._cache = new ByteLRU(0);
    this._tilesPromise = null;
  }

  // Footer-stat predicate for one row group (conservative: kept when stats are absent).
  _rgMatches(i, bbox, scale) {
    const [qx0, qy0, qx1, qy1] = bbox;
    const bb = this.plan.rowGroupBbox(i);
    const sc = this.plan.rowGroupScale(i);
    const spatial = bb.length === 0 || !(bb[2] < qx0 || bb[0] > qx1 || bb[3] < qy0 || bb[1] > qy1);
    const scaleOk = sc.length === 0 || (sc[0] <= scale && scale < sc[1]);
    return spatial && scaleOk;
  }

  /** Row-group indices that could contribute at this viewport + scale (footer-stat pruning). */
  pruneRowGroups(bbox, scale) {
    const keep = [];
    for (let i = 0; i < this.numRowGroups; i++) if (this._rgMatches(i, bbox, scale)) keep.push(i);
    return keep;
  }

  // Lazily fetch + parse the embedded tile_pyramid directory ({z}/{x}/{y} -> row groups).
  async _tileDirectory(signal, stats) {
    const td = this.geoLod.tiles;
    if (!td || td.scheme !== "xyz" || this.footerStart == null || this._tilesBroken) return null;
    if (!this._tilesPromise) {
      const start = this.footerStart - td.footer_offset;
      const p = (async () => {
        const blob = await this.ranged(start, start + td.length, signal);
        if (stats) { stats.bytesFetched += blob.length; stats.requests += 1; }
        return parseTilePyramid(blob);
      })();
      // A failed/aborted fetch must not poison later queries: clear so the next call retries.
      p.catch(() => { if (this._tilesPromise === p) this._tilesPromise = null; });
      this._tilesPromise = p;
    }
    return this._tilesPromise;
  }

  /**
   * Row-group candidates for viewport + scale via the tile_pyramid directory: O(covering tiles)
   * lookups instead of a linear scan over all row-group stats.  Returns null to fall back to
   * `pruneRowGroups` — when the file has no directory, the zoom is outside [minzoom, maxzoom]
   * (the writer's documented fallback), or the directory can't be read.  Candidates are
   * re-verified against the exact footer stats, so the result is the same set the linear scan
   * keeps.  (The directory's scale filter is evaluated at integer zooms; we union floor+ceil of
   * the query zoom, which only misses a visibility band strictly inside one zoom step —
   * impossible for real row-group spans.)
   */
  async _tileCandidates(bbox, scale, signal, stats) {
    const td = this.geoLod.tiles;
    if (!td || this._tilesBroken) return null;
    const zoom = scaleToZoom(scale);
    const zlo = Math.floor(zoom), zhi = Math.ceil(zoom);
    if (zlo < td.minzoom || zhi > td.maxzoom) return null;
    let dir;
    try {
      dir = await this._tileDirectory(signal, stats);
    } catch (e) {
      if (e && e.name === "AbortError") throw e;
      this._tilesBroken = true; // unreadable blob — don't retry every query
      return null;
    }
    if (!dir) return null;
    const cand = new Set();
    for (const z of zlo === zhi ? [zlo] : [zlo, zhi]) {
      const tiles = coveringTiles(bbox, z);
      if (tiles.length > 1024) return null; // viewport absurdly wide for this zoom — scan instead
      for (const [x, y] of tiles) {
        const ids = dir.map.get(`${z}/${x}/${y}`);
        if (ids) for (const i of ids) cand.add(i);
      }
    }
    const keep = [];
    for (const i of [...cand].sort((a, b) => a - b)) if (this._rgMatches(i, bbox, scale)) keep.push(i);
    return keep;
  }

  // Row groups for a viewport + scale: tile directory when available, else the stats scan.
  async _selectRowGroups(bbox, scale, signal, stats) {
    const viaTiles = await this._tileCandidates(bbox, scale, signal, stats);
    return viaTiles ? { rgs: viaTiles, pruning: "tile_pyramid" } : { rgs: this.pruneRowGroups(bbox, scale), pruning: "stats_scan" };
  }

  // The geometry column actually fetched at this scale and the full projected column list
  // (must match streamQuery's projection).  When `gpu` and a struct-of-arrays column exists
  // for the LOD geometry (line/point), fetch + decode IT instead of WKB — same pruning, no WKB
  // parse; `gpu:false` forces the WKB (CPU transcode) path.  `overview` surfaces the class list
  // when a coarse overview level (geometry for only a few important classes) is active.
  _columnsForScale(scale, gpu, attribute) {
    const lodCol = this.geomColumnForScale(scale);
    const lodLevel = (this.geoLod.geometric_levels || []).find((g) => g.column === lodCol);
    const soa = gpu ? (this.geoLod.gpu && this.geoLod.gpu.soa || []).find((d) => d.source_column === lodCol) : null;
    const useSoa = soa && [0, 1, 4, 5].includes(soa.geometry_type); // point/line/multi (not polygon)
    const col = useSoa ? soa.column : lodCol;
    const names = [col, this.plan.bboxColumn, this.plan.visMinColumn, this.plan.visMaxColumn];
    if (attribute) names.push(attribute);
    return { col, names, useSoa, overview: lodLevel && lodLevel.overview ? lodLevel.overview.classes : null };
  }

  // Unique, sorted column-chunk byte ranges for the given row groups + column names.
  // Chunks (not merged spans) are the cache unit: their ranges are stable across queries.
  _chunksFor(rgs, names, seenKeys = new Set()) {
    const chunks = [];
    for (const i of rgs) {
      const r = this.plan.columnRanges(i, names); // [start,len, start,len, ...]
      for (let k = 0; k < r.length; k += 2) {
        const start = r[k], end = r[k] + r[k + 1];
        const key = `${start}:${end}`;
        if (!seenKeys.has(key)) { seenKeys.add(key); chunks.push({ start, end, key }); }
      }
    }
    chunks.sort((a, b) => a.start - b.start);
    return chunks;
  }

  // Resolve chunk bytes: LRU first, then the misses coalesced into parallel ranged fetches.
  // Returns key -> bytes for every chunk; updates `stats` {bytesFetched, bytesCached, requests}.
  async _fetchChunks(chunks, signal, stats) {
    const parts = new Map();
    const missing = [];
    for (const c of chunks) {
      const hit = this._cache.get(c.key);
      if (hit) { parts.set(c.key, hit); stats.bytesCached += hit.length; }
      else missing.push(c);
    }
    const GAP = 8192;
    const spans = [];
    for (const c of missing) {
      const last = spans[spans.length - 1];
      if (last && c.start <= last.end + GAP) { last.end = Math.max(last.end, c.end); last.chunks.push(c); }
      else spans.push({ start: c.start, end: c.end, chunks: [c] });
    }
    await mapLimit(spans, this.concurrency, async (sp) => {
      const bytes = await this.ranged(sp.start, sp.end, signal);
      if (bytes.length !== sp.end - sp.start)
        throw new Error(`range ${sp.start}-${sp.end}: got ${bytes.length} bytes, expected ${sp.end - sp.start}`);
      stats.bytesFetched += bytes.length;
      stats.requests += 1;
      for (const c of sp.chunks) {
        const copy = new Uint8Array(bytes.subarray(c.start - sp.start, c.end - sp.start)); // own the bytes
        parts.set(c.key, copy);
        this._cache.set(c.key, copy);
      }
    }, signal);
    throwIfAborted(signal);
    return parts;
  }

  // A scale just inside the next finer LOD band, or null when already on the finest (primary).
  _nextFinerScale(scale) {
    const lvl = (this.geoLod.geometric_levels || []).find(
      (g) => g.applicable_range.min_scale <= scale && scale < g.applicable_range.max_scale
    );
    if (!lvl || !(lvl.applicable_range.min_scale > 0)) return null;
    return lvl.applicable_range.min_scale * (1 - 1e-9);
  }

  /**
   * Warm the byte cache in the background so upcoming views render instantly: fetches (but does
   * not decode) the column chunks for `bbox` at the current LOD **and** — unless
   * `nextLod: false` — at the next finer LOD, so a zoom-in finds its bytes already local.
   * Pad `bbox` beyond the viewport so small pans are covered too.  Safe to fire-and-forget;
   * cancel with `signal` when the view moves on.  Returns { bytesFetched, bytesCached,
   * requests, chunks, scales }.
   */
  async prefetch({ bbox, zoom, scale, attribute, attributes, gpu = true, nextLod = true, signal } = {}) {
    attribute = attribute || (attributes && attributes[0]) || undefined;
    const s = scale != null ? scale : zoomToScale(zoom ?? 0);
    const stats = { bytesFetched: 0, bytesCached: 0, requests: 0 };
    const scales = [s];
    if (nextLod) {
      const finer = this._nextFinerScale(s);
      if (finer != null) scales.push(finer);
    }
    const seenKeys = new Set();
    const chunks = [];
    for (const sc of scales) {
      const { rgs } = await this._selectRowGroups(bbox, sc, signal, stats);
      const { names } = this._columnsForScale(sc, gpu, attribute);
      chunks.push(...this._chunksFor(rgs, names, seenKeys));
    }
    chunks.sort((a, b) => a.start - b.start);
    await this._fetchChunks(chunks, signal, stats);
    return { ...stats, chunks: chunks.length, scales };
  }

  /**
   * Stream a viewport + zoom query.  Fetches only the **columns it needs** (the chosen
   * geometry-LOD column + bbox + visibility + the requested attribute) for the surviving
   * row groups — not the whole file, not whole row-group spans.  Fetches run in parallel
   * (`concurrency`), reuse the byte LRU across queries, and abort via `signal`.  Returns
   *   { count, geomColumn, binary, attributes, rowGroupsFetched, rowGroupsTotal,
   *     bytesFetched, bytesCached, requests, columnsFetched, pruning }
   */
  async query({ bbox, zoom, scale, attribute, attributes, gpu = true, signal } = {}) {
    attribute = attribute || (attributes && attributes[0]) || undefined;
    const s = scale != null ? scale : zoomToScale(zoom ?? 0);
    throwIfAborted(signal);
    const stats = { bytesFetched: 0, bytesCached: 0, requests: 0 };

    // Row-group pruning: tile_pyramid directory when present + in range, else footer-stat scan.
    const { rgs, pruning } = await this._selectRowGroups(bbox, s, signal, stats);
    const { col, names, useSoa, overview } = this._columnsForScale(s, gpu, attribute);

    const chunks = this._chunksFor(rgs, names);
    const parts = await this._fetchChunks(chunks, signal, stats);

    // Assemble the sparse segments (one per chunk) for the WASM decoder.
    const segOffsets = new Float64Array(chunks.length);
    const segLens = new Uint32Array(chunks.length);
    let total = 0;
    for (const c of chunks) total += c.end - c.start;
    const segBytes = new Uint8Array(total);
    let o = 0;
    for (let k = 0; k < chunks.length; k++) {
      const b = parts.get(chunks[k].key);
      segOffsets[k] = chunks[k].start;
      segLens[k] = b.length;
      segBytes.set(b, o);
      o += b.length;
    }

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
      overview,
      rowGroupsFetched: rgs.length, rowGroupsTotal: this.numRowGroups,
      bytesFetched: stats.bytesFetched, bytesCached: stats.bytesCached, requests: stats.requests,
      columnsFetched: names, pruning,
    };
  }
}
