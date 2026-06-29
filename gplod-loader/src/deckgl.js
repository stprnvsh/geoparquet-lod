// deck.gl binary-attribute adapter.  Maps a GPLODSource.query() result to a deck.gl
// binary `data` object + a layer factory.  deck.gl is a peer dependency.

/** Framework-agnostic: turn a query result into a deck.gl binary `data` object. */
export function toBinaryData(result) {
  const b = result.binary;
  if (b.type === "point") {
    return {
      length: result.count,
      attributes: { getPosition: { value: b.positions, size: 2 } },
    };
  }
  if (b.type === "polygon") {
    return {
      length: b.length,
      startIndices: b.polygonIndices, // polygon starts, in ring units
      attributes: { getPolygon: { value: b.positions, size: 2 } },
      __rings: b.primitivePolygonIndices,
    };
  }
  // line
  return {
    length: b.length,
    startIndices: b.startIndices,
    attributes: { getPath: { value: b.positions, size: 2 } },
  };
}

/**
 * Build a deck.gl layer from a query result.  Pass the deck.gl layer classes you use
 * (so this package needs no hard dependency on a specific deck.gl build):
 *
 *   import { PathLayer, ScatterplotLayer, SolidPolygonLayer } from '@deck.gl/layers';
 *   const layer = makeDeckLayer(result, { PathLayer, ScatterplotLayer, SolidPolygonLayer,
 *                                         id: 'roads', color: i => palette[result.attributes.type[i]] });
 *
 * `color` / `getWidth` may be a constant or a function (i, result) => value.  Functions are
 * used as deck.gl *per-object* accessors (called once per feature with the object index), so
 * they stay correctly aligned with the binary geometry regardless of vertex counts.
 */
export function makeDeckLayer(result, opts = {}) {
  const { id = "gplod", color, width = 1, radius = 30, getWidth, PathLayer, ScatterplotLayer, SolidPolygonLayer, ...rest } = opts;
  const data = toBinaryData(result);
  const constColor = Array.isArray(color) ? color : [80, 160, 255, 220];
  // Per-object accessor: deck calls it once per feature; info.index is the feature index.
  const colorAccessor = typeof color === "function" ? (_, info) => color(info.index, result) : constColor;
  // Changing this forces deck to re-evaluate the accessors when the query result changes.
  const trigger = `${result.geomColumn}:${result.count}:${Math.round((result.scale || 0))}`;

  if (result.geometryType === "point") {
    if (!ScatterplotLayer) throw new Error("pass ScatterplotLayer in opts");
    return new ScatterplotLayer({
      id, data, getRadius: radius, radiusUnits: "meters",
      getFillColor: colorAccessor, updateTriggers: { getFillColor: trigger },
      ...rest,
    });
  }
  if (result.geometryType === "polygon") {
    if (!SolidPolygonLayer) throw new Error("pass SolidPolygonLayer in opts");
    return new SolidPolygonLayer({
      id, data, _normalize: false,
      getFillColor: colorAccessor, updateTriggers: { getFillColor: trigger },
      ...rest,
    });
  }
  if (!PathLayer) throw new Error("pass PathLayer in opts");
  const widthAccessor = typeof getWidth === "function" ? (_, info) => getWidth(info.index, result) : width;
  return new PathLayer({
    id, data, _pathType: "open", widthUnits: "pixels", capRounded: true, jointRounded: true,
    getColor: colorAccessor, getWidth: widthAccessor,
    updateTriggers: { getColor: trigger, getWidth: trigger },
    ...rest,
  });
}

// ---------------------------------------------------------------- M3: MapLibre style binding
// Bind a (subset of a) MapLibre GL style to deck.gl layers over a GP-LOD query result, so a map
// client can render GP-LOD by style alone.  Supports fill/line/circle layer types, constant +
// data-driven `match`/`case`/`get` paint expressions, and `interpolate`-by-zoom (evaluated at the
// result's zoom).  Glyphs/sprites/symbol layers stay the renderer's job (skipped) — the documented
// data↔renderer seam.

function _hex(h) {
  h = h.replace("#", "");
  if (h.length === 3) h = h.split("").map((c) => c + c).join("");
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16), 255];
}
function parseColor(c) {
  if (Array.isArray(c)) return c.length >= 3 ? c : null;        // already an expression or rgba
  if (typeof c !== "string") return [80, 160, 255, 220];
  if (c[0] === "#") return _hex(c);
  const m = c.match(/rgba?\(([^)]+)\)/);
  if (m) {
    const p = m[1].split(",").map((v) => parseFloat(v));
    return [p[0], p[1], p[2], p.length > 3 ? Math.round(p[3] * 255) : 255];
  }
  return [80, 160, 255, 220];
}

// Evaluate a MapLibre paint value into a per-feature accessor `(featureIndex) => value`.
// `kind` ∈ {color, number}. Supports literals, ["get",f], ["match",input,...], ["case",...],
// ["interpolate",["linear"],["zoom"],...] (constant at the query zoom). Unknown → constant.
function styleAccessor(value, result, kind, zoom) {
  const conv = kind === "color" ? parseColor : (v) => v;
  if (!Array.isArray(value)) {
    const c = conv(value);
    return () => c;
  }
  const op = value[0];
  const attrs = result.attributes || {};
  const getField = (e) => (Array.isArray(e) && e[0] === "get" ? e[1] : null);

  if (op === "get") {
    const f = value[1];
    return (i) => (attrs[f] ? attrs[f][i] : null);
  }
  if (op === "match") {
    const field = getField(value[1]);
    const fallback = conv(value[value.length - 1]);
    const map = new Map();
    for (let k = 2; k < value.length - 1; k += 2) {
      const keys = Array.isArray(value[k]) ? value[k] : [value[k]];
      for (const key of keys) map.set(key, conv(value[k + 1]));
    }
    return (i) => {
      const v = field && attrs[field] ? attrs[field][i] : null;
      return map.has(v) ? map.get(v) : fallback;
    };
  }
  if (op === "case") {
    // ["case", cond1, out1, ..., default] with cond like ["==",["get",f],val]
    const clauses = [];
    for (let k = 1; k < value.length - 1; k += 2) clauses.push([value[k], conv(value[k + 1])]);
    const fallback = conv(value[value.length - 1]);
    const test = (cond, i) => {
      if (!Array.isArray(cond)) return !!cond;
      const [cop, a, b] = cond;
      const lhs = getField(a) ? (attrs[getField(a)] ? attrs[getField(a)][i] : null) : a;
      if (cop === "==") return lhs === b;
      if (cop === "!=") return lhs !== b;
      if (cop === "in") return Array.isArray(b) && b.includes(lhs);
      return false;
    };
    return (i) => {
      for (const [cond, out] of clauses) if (test(cond, i)) return out;
      return fallback;
    };
  }
  if (op === "interpolate") {
    // ["interpolate",["linear"],["zoom"], z0,v0, z1,v1, ...] → evaluate at the query zoom
    const stops = [];
    for (let k = 3; k < value.length; k += 2) stops.push([value[k], conv(value[k + 1])]);
    let out = stops.length ? stops[0][1] : 0;
    for (const [z, v] of stops) if (zoom >= z) out = v;
    return () => out;
  }
  const c = conv(value);
  return () => (Array.isArray(c) || typeof c === "number" || typeof c === "string" ? c : null);
}

const _TYPE_FOR = { fill: "polygon", line: "line", circle: "point" };

/**
 * Map a MapLibre style to an array of deck.gl layers over a GP-LOD `result`.
 *
 *   const layers = makeStyleLayers(styleJson, result,
 *     { PathLayer, SolidPolygonLayer, ScatterplotLayer, sourceLayer: 'roads' });
 *
 * Only style layers whose `source-layer` matches `sourceLayer` (or all, if unset) and whose type
 * matches the result's geometry are produced.  Returns [] for non-matching geometry.
 */
export function makeStyleLayers(style, result, opts = {}) {
  const { PathLayer, SolidPolygonLayer, ScatterplotLayer, sourceLayer = null } = opts;
  const zoom = result.zoom != null ? result.zoom
    : result.scale ? Math.log2(559082264.0287178 / result.scale) : 0;
  const data = toBinaryData(result);
  const out = [];
  for (const sl of style.layers || []) {
    const want = _TYPE_FOR[sl.type];
    if (!want || want !== result.geometryType) continue;                 // skip symbol/raster/etc.
    if (sourceLayer && sl["source-layer"] && sl["source-layer"] !== sourceLayer) continue;
    if (sl.layout && sl.layout.visibility === "none") continue;
    const paint = sl.paint || {};
    const trig = `${sl.id}:${result.geomColumn}:${result.count}`;
    if (want === "polygon") {
      if (!SolidPolygonLayer) continue;
      out.push(new SolidPolygonLayer({
        id: sl.id, data, _normalize: false,
        getFillColor: styleAccessor(paint["fill-color"] ?? [80, 160, 255, 200], result, "color", zoom),
        opacity: paint["fill-opacity"] ?? 1, updateTriggers: { getFillColor: trig },
      }));
    } else if (want === "line") {
      if (!PathLayer) continue;
      out.push(new PathLayer({
        id: sl.id, data, _pathType: "open", widthUnits: "pixels", capRounded: true, jointRounded: true,
        getColor: styleAccessor(paint["line-color"] ?? [80, 160, 255, 220], result, "color", zoom),
        getWidth: styleAccessor(paint["line-width"] ?? 1, result, "number", zoom),
        updateTriggers: { getColor: trig, getWidth: trig },
      }));
    } else if (want === "point") {
      if (!ScatterplotLayer) continue;
      out.push(new ScatterplotLayer({
        id: sl.id, data, radiusUnits: "pixels",
        getRadius: styleAccessor(paint["circle-radius"] ?? 3, result, "number", zoom),
        getFillColor: styleAccessor(paint["circle-color"] ?? [80, 160, 255, 220], result, "color", zoom),
        updateTriggers: { getFillColor: trig, getRadius: trig },
      }));
    }
  }
  return out;
}

/**
 * A self-managing deck.gl layer wrapper: re-queries the source on viewport change and
 * returns an updated layer.  Use inside your onViewStateChange handler.
 *
 *   const lod = new GPLODDeckController(source, { PathLayer, color });
 *   const layer = lod.layerFor({ bbox, zoom });   // call on each view change
 */
export class GPLODDeckController {
  constructor(source, opts = {}) {
    this.source = source;
    this.opts = opts;
    this._last = null;
  }
  layerFor({ bbox, zoom, scale, attributes }) {
    const result = this.source.query({ bbox, zoom, scale, attributes: attributes || this.opts.attributes || [] });
    this._last = result;
    return makeDeckLayer(result, this.opts);
  }
  get lastResult() {
    return this._last;
  }
}
