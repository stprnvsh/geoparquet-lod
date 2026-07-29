// GPLODCollection — a multi-shard manager.  Routes a viewport query to the GP-LOD shards
// that intersect it (STAC-driven), lazily loads + LRU-caches each shard's GPLODSource,
// queries each, and merges the per-shard GPU binaries into one deck.gl-ready result.

import { GPLODSource } from "./index.js";
import { loadCatalogShards, shardsForBbox } from "./stac.js";

async function defaultLoader(url) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`fetch ${url}: ${resp.status}`);
  return new Uint8Array(await resp.arrayBuffer());
}

export class GPLODCollection {
  /** shards: [{ id, url, bbox }].
   *  opts.loader(url)->Uint8Array lets Node/tests inject fs (whole-shard mode).
   *  opts.sourceFactory(url)->Promise<source> overrides how a shard is opened — e.g.
   *  `(url) => GPLODStreamSource.fromUrl(url)` to byte-range-stream each shard instead of
   *  loading it whole. The source just needs a `.query({bbox,zoom,scale,attributes})`. */
  constructor(shards, { loader = defaultLoader, maxLoaded = 64, sourceFactory } = {}) {
    this.shards = shards;
    this.loader = loader;
    this.maxLoaded = maxLoaded;
    this.sourceFactory = sourceFactory || ((url) => loader(url).then((b) => GPLODSource.fromBytes(b)));
    this._sources = new Map(); // url -> Promise<source> (insertion order = LRU)
    this._geometryType = null;
  }

  static async fromCatalog(catalog, opts = {}) {
    return new GPLODCollection(await loadCatalogShards(catalog, opts), opts);
  }
  static fromShards(shards, opts = {}) {
    return new GPLODCollection(shards, opts);
  }

  _source(url) {
    let p = this._sources.get(url);
    if (p) {
      // touch: move to most-recently-used end
      this._sources.delete(url);
      this._sources.set(url, p);
      return p;
    }
    p = this.sourceFactory(url);
    this._sources.set(url, p);
    // LRU eviction (free WASM memory of the least-recently-used shard)
    while (this._sources.size > this.maxLoaded) {
      const oldest = this._sources.keys().next().value;
      const ev = this._sources.get(oldest);
      this._sources.delete(oldest);
      Promise.resolve(ev).then((src) => { try { src.free?.(); } catch {} }).catch(() => {});
    }
    return p;
  }

  /** Shards whose footprint intersects the viewport (all shards if bbox omitted). */
  route(bbox) {
    return bbox ? shardsForBbox(this.shards, bbox) : this.shards.slice();
  }

  /** Union of all shard footprints [minx, miny, maxx, maxy] (for centring a map). */
  bounds() {
    let mnx = Infinity, mny = Infinity, mxx = -Infinity, mxy = -Infinity;
    for (const s of this.shards) {
      if (!s.bbox) continue;
      mnx = Math.min(mnx, s.bbox[0]); mny = Math.min(mny, s.bbox[1]);
      mxx = Math.max(mxx, s.bbox[2]); mxy = Math.max(mxy, s.bbox[3]);
    }
    return Number.isFinite(mnx) ? [mnx, mny, mxx, mxy] : null;
  }

  /**
   * Query all intersecting shards and merge.  Returns
   *   { count, scale, zoom, geometryType, geomColumn, binary, attributes, perShard }
   */
  async query({ bbox, zoom, scale, attributes = [], signal }) {
    const hits = this.route(bbox);
    const results = await Promise.all(
      hits.map(async (s) => {
        const src = await this._source(s.url);
        const result = await Promise.resolve(src.query({ bbox, zoom, scale, attributes, signal }));
        return { id: s.id, result };
      })
    );
    if (results[0]) this._geometryType = results[0].result.geometryType;
    const live = results.filter((r) => r.result.count > 0);
    const merged = mergeResults(live.map((r) => r.result), attributes, this._geometryType);
    return {
      ...merged,
      perShard: results,
      shardsRouted: hits.length,
      shardsWithData: live.length,
      shardsTotal: this.shards.length,
      bytesFetched: results.reduce((a, r) => a + (r.result.bytesFetched || 0), 0),
      rowGroupsFetched: results.reduce((a, r) => a + (r.result.rowGroupsFetched || 0), 0),
    };
  }
}

/** Concatenate per-shard query results into one binary (point / line / polygon). */
export function mergeResults(results, attributes = [], geometryTypeHint = "line") {
  const attrsOut = Object.fromEntries(attributes.map((a) => [a, []]));
  if (results.length === 0) {
    const empty = {
      point: { type: "point", positions: new Float64Array(0) },
      polygon: { type: "polygon", positions: new Float64Array(0), polygonIndices: new Uint32Array([0]), primitivePolygonIndices: new Uint32Array([0]), length: 0 },
      line: { type: "line", positions: new Float64Array(0), startIndices: new Uint32Array([0]), length: 0 },
    }[geometryTypeHint] || { type: geometryTypeHint, positions: new Float64Array(0) };
    return { count: 0, geometryType: geometryTypeHint, geomColumn: null, scale: null, zoom: null, binary: empty, attributes: attrsOut };
  }
  const gt = results[0].geometryType;
  const meta = { count: 0, geometryType: gt, geomColumn: results[0].geomColumn, scale: results[0].scale, zoom: results[0].zoom };

  // Attributes — pad to each shard's feature count so they stay index-aligned with geometry.
  for (const r of results) {
    meta.count += r.count;
    for (const a of attributes) {
      const v = r.attributes[a];
      for (let i = 0; i < r.count; i++) attrsOut[a].push(v ? v[i] : null);
    }
  }

  if (gt === "point") {
    const total = results.reduce((n, r) => n + r.binary.positions.length, 0);
    const positions = new Float64Array(total);
    let o = 0;
    for (const r of results) { positions.set(r.binary.positions, o); o += r.binary.positions.length; }
    return { ...meta, binary: { type: "point", positions }, attributes: attrsOut };
  }

  if (gt === "polygon") {
    let vtot = 0, ringTot = 0, polyTot = 0;
    for (const r of results) {
      vtot += r.binary.positions.length;
      ringTot += r.binary.primitivePolygonIndices.length - 1;
      polyTot += r.binary.length;
    }
    const positions = new Float64Array(vtot);
    const ringStarts = new Uint32Array(ringTot + 1);
    const polyStarts = new Uint32Array(polyTot + 1);
    let vOff = 0, vBase = 0, ringOff = 0, ringBase = 0, polyOff = 0;
    for (const r of results) {
      positions.set(r.binary.positions, vOff);
      const ring = r.binary.primitivePolygonIndices; // vertex offsets
      for (let i = 1; i < ring.length; i++) ringStarts[ringOff + i] = ring[i] + vBase;
      const poly = r.binary.polygonIndices; // ring offsets
      for (let i = 1; i < poly.length; i++) polyStarts[polyOff + i] = poly[i] + ringBase;
      vOff += r.binary.positions.length;
      vBase += r.binary.positions.length / 2;
      ringOff += ring.length - 1;
      ringBase += ring.length - 1;
      polyOff += r.binary.length;
    }
    return { ...meta, binary: { type: "polygon", positions, polygonIndices: polyStarts, primitivePolygonIndices: ringStarts, length: polyTot }, attributes: attrsOut };
  }

  // line
  let vtot = 0, ptot = 0;
  for (const r of results) { vtot += r.binary.positions.length; ptot += r.binary.length; }
  const positions = new Float64Array(vtot);
  const startIndices = new Uint32Array(ptot + 1);
  let vOff = 0, pOff = 0, vBase = 0;
  for (const r of results) {
    positions.set(r.binary.positions, vOff);
    const si = r.binary.startIndices;
    for (let i = 1; i < si.length; i++) startIndices[pOff + i] = si[i] + vBase;
    pOff += r.binary.length;
    vOff += r.binary.positions.length;
    vBase += r.binary.positions.length / 2;
  }
  return { ...meta, binary: { type: "line", positions, startIndices, length: ptot }, attributes: attrsOut };
}
