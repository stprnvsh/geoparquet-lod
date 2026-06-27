// MapLibre GL adapter.  Feeds a GP-LOD source into a GeoJSON source that re-queries on
// move/zoom, using the map's own zoom to drive GP-LOD scale selection.

import { resultToFeatureCollection } from "./wkb.js";

/**
 * Attach a GP-LOD source to a MapLibre map as a self-updating GeoJSON source + layer.
 *   const ctl = attachMapLibre(map, source, { attributes: ['type'], paint: {...} });
 * Returns a controller with `.refresh()` and `.remove()`.
 */
export function attachMapLibre(map, source, opts = {}) {
  const {
    sourceId = "gplod",
    layerId = "gplod-layer",
    attributes = [],
    type, // 'line' | 'circle' | 'fill'; inferred if omitted
    paint = {},
    prefetch = 1.25,
  } = opts;

  const inferLayerType = () =>
    source.geometryType === "point" ? "circle" : source.geometryType === "polygon" ? "fill" : "line";

  function currentQuery() {
    const b = map.getBounds();
    const cx = (b.getWest() + b.getEast()) / 2;
    const cy = (b.getSouth() + b.getNorth()) / 2;
    const hw = ((b.getEast() - b.getWest()) / 2) * prefetch;
    const hh = ((b.getNorth() - b.getSouth()) / 2) * prefetch;
    return { bbox: [cx - hw, cy - hh, cx + hw, cy + hh], zoom: map.getZoom(), attributes };
  }

  function refresh() {
    const result = source.query(currentQuery());
    const fc = resultToFeatureCollection(source, result);
    const src = map.getSource(sourceId);
    if (src) src.setData(fc);
    return result;
  }

  map.addSource(sourceId, { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  map.addLayer({
    id: layerId,
    type: type || inferLayerType(),
    source: sourceId,
    paint: Object.keys(paint).length ? paint : defaultPaint(type || inferLayerType()),
  });

  const onMove = () => refresh();
  map.on("moveend", onMove);
  refresh();

  return {
    refresh,
    remove() {
      map.off("moveend", onMove);
      if (map.getLayer(layerId)) map.removeLayer(layerId);
      if (map.getSource(sourceId)) map.removeSource(sourceId);
    },
  };
}

function defaultPaint(t) {
  if (t === "circle") return { "circle-radius": 3, "circle-color": "#3b82f6" };
  if (t === "fill") return { "fill-color": "#3b82f6", "fill-opacity": 0.4 };
  return { "line-color": "#3b82f6", "line-width": 1.2 };
}
