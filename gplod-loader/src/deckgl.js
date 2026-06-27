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
