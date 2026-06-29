// M3 — verify makeStyleLayers maps a MapLibre style (layer types + paint expressions) to deck.gl
// layers reading GP-LOD columns.  Pure-JS (mock deck.gl classes capture props).  Run:
//   node gplod-loader/examples/node-style-verify.mjs
import { makeStyleLayers } from "../src/deckgl.js";

// mock deck.gl layer classes — just capture the props
class Mock { constructor(p) { Object.assign(this, p); this._type = new.target.name; } }
class PathLayer extends Mock {}
class SolidPolygonLayer extends Mock {}
class ScatterplotLayer extends Mock {}

// a GP-LOD line query result with a `road_class` attribute
const result = {
  geometryType: "line", geomColumn: "geometry_z10", count: 4, scale: 68247, zoom: 13,
  binary: { type: "line", positions: new Float64Array([0, 0, 1, 1]), startIndices: new Uint32Array([0, 2, 4]), length: 4 },
  attributes: { road_class: ["motorway", "residential", "primary", "service"] },
};

// a MapLibre style: a road-casing pattern with match-color + zoom-interpolated width, plus a
// symbol layer (must be ignored) and a polygon layer (wrong geometry, must be skipped).
const style = {
  layers: [
    { id: "bg", type: "background", paint: { "background-color": "#000" } },
    { id: "labels", type: "symbol", "source-layer": "roads" },
    { id: "landuse", type: "fill", "source-layer": "roads", paint: { "fill-color": "#eee" } },
    {
      id: "roads", type: "line", "source-layer": "roads",
      paint: {
        "line-color": ["match", ["get", "road_class"], "motorway", "#e8442c", ["primary", "trunk"], "#f0a020", "#78c88c"],
        "line-width": ["interpolate", ["linear"], ["zoom"], 6, 0.5, 12, 2, 16, 6],
      },
    },
  ],
};

const layers = makeStyleLayers(style, result, { PathLayer, SolidPolygonLayer, ScatterplotLayer, sourceLayer: "roads" });

let ok = true;
const fail = (m) => { ok = false; console.log("  FAIL:", m); };

if (layers.length !== 1) fail(`expected 1 layer (line), got ${layers.length} [${layers.map((l) => l.id)}]`);
const road = layers[0];
if (!road || road._type !== "PathLayer" || road.id !== "roads") fail("road layer is not the PathLayer");

// color accessor: match on road_class
const col = road.getColor;
const expect = (i, c, name) => {
  const got = col(i);
  if (JSON.stringify(got) !== JSON.stringify(c)) fail(`color[${i}] (${name}) = ${JSON.stringify(got)}, want ${JSON.stringify(c)}`);
};
expect(0, [232, 68, 44, 255], "motorway");
expect(1, [120, 200, 140, 255], "residential→default");
expect(2, [240, 160, 32, 255], "primary");

// width accessor: interpolate-by-zoom evaluated at zoom 13 → between the z12(2) and z16(6) stops, picks z12 stop=2
const w = road.getWidth;
if (w(0) !== 2) fail(`width at zoom 13 = ${w(0)}, want 2 (z12 stop)`);

console.log(`M3 makeStyleLayers: 1 PathLayer, match-color + zoom-width — ${ok ? "PASS ✅" : "FAIL ❌"}`);
process.exit(ok ? 0 : 1);
