// kepler.gl adapter.  kepler ingests data via `addDataToMap({ datasets: { data: { fields, rows } } })`
// or GeoJSON.  This adapter materialises the GP-LOD selection (for the current viewport/zoom)
// into a kepler dataset, with the geometry as GeoJSON in a `_geojson` field (kepler auto-detects it).

import { wkbToGeoJSON } from "./wkb.js";

/**
 * Build a kepler.gl dataset from a GP-LOD source at a given viewport + zoom.
 *   const dataset = toKeplerDataset(source, { bbox, zoom, attributes: ['type','name'] });
 *   dispatch(addDataToMap({ datasets: dataset, options: { centerMap: true } }));
 */
export function toKeplerDataset(source, { bbox, zoom, scale, attributes = [], label = "gplod" } = {}) {
  const result = source.query({ bbox, zoom, scale, attributes });
  const rows = result.rows;
  const col = source._wkbColumn(result.geomColumn);

  const fields = [
    { name: "_geojson", type: "geojson" },
    ...attributes.map((a) => ({ name: a, type: inferType(result.attributes[a]) })),
  ];

  const data = new Array(rows.length);
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    const geom = wkbToGeoJSON(col.buffer, col.offsets[r], col.offsets[r + 1]);
    const row = [geom];
    for (const a of attributes) row.push(result.attributes[a][i]);
    data[i] = row;
  }
  return { [label]: { data: { fields, rows: data }, info: { id: label, label } } };
}

function inferType(arr) {
  return arr instanceof Float64Array ? "real" : "string";
}
