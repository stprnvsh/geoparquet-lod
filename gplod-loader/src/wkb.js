// Minimal WKB -> GeoJSON geometry decoder (JS), for the kepler.gl / MapLibre GeoJSON paths.
// The hot deck.gl path uses the WASM binary transcode instead; this is for GeoJSON consumers.

export function wkbToGeoJSON(buffer, start, end) {
  const view = new DataView(buffer.buffer, buffer.byteOffset + start, end - start);
  const c = { p: 0 };
  return readGeom(view, c);
}

function readGeom(view, c) {
  const le = view.getUint8(c.p) === 1;
  c.p += 1;
  const type = view.getUint32(c.p, le);
  c.p += 4;
  const base = (type & 0x7fffffff) % 1000;
  const dims = ((type & 0x7fffffff) > 1000 || (type & 0x80000000)) ? 3 : 2; // skip Z if present
  switch (base) {
    case 1:
      return { type: "Point", coordinates: readPt(view, c, le, dims) };
    case 2:
      return { type: "LineString", coordinates: readLine(view, c, le, dims) };
    case 3:
      return { type: "Polygon", coordinates: readPoly(view, c, le, dims) };
    case 4:
      return { type: "MultiPoint", coordinates: readMulti(view, c, le).map((g) => g.coordinates) };
    case 5:
      return { type: "MultiLineString", coordinates: readMulti(view, c, le).map((g) => g.coordinates) };
    case 6:
      return { type: "MultiPolygon", coordinates: readMulti(view, c, le).map((g) => g.coordinates) };
    default:
      return null;
  }
}

function readPt(view, c, le, dims) {
  const x = view.getFloat64(c.p, le);
  const y = view.getFloat64(c.p + 8, le);
  c.p += 8 * dims;
  return [x, y];
}
function readLine(view, c, le, dims) {
  const n = view.getUint32(c.p, le);
  c.p += 4;
  const out = new Array(n);
  for (let i = 0; i < n; i++) out[i] = readPt(view, c, le, dims);
  return out;
}
function readPoly(view, c, le, dims) {
  const nr = view.getUint32(c.p, le);
  c.p += 4;
  const rings = new Array(nr);
  for (let i = 0; i < nr; i++) rings[i] = readLine(view, c, le, dims);
  return rings;
}
function readMulti(view, c, le) {
  const ng = view.getUint32(c.p, le);
  c.p += 4;
  const out = new Array(ng);
  for (let i = 0; i < ng; i++) out[i] = readGeom(view, c);
  return out;
}

/** Build a GeoJSON FeatureCollection from a query result (for MapLibre / kepler GeoJSON). */
export function resultToFeatureCollection(source, result) {
  const col = source._wkbColumn(result.geomColumn);
  const rows = result.rows;
  const features = new Array(rows.length);
  const attrNames = Object.keys(result.attributes || {});
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    const properties = {};
    for (const a of attrNames) properties[a] = result.attributes[a][i];
    features[i] = {
      type: "Feature",
      geometry: wkbToGeoJSON(col.buffer, col.offsets[r], col.offsets[r + 1]),
      properties,
    };
  }
  return { type: "FeatureCollection", features };
}
