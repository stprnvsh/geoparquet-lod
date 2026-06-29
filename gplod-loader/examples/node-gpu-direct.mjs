// Prove the module hands deck.gl/kepler GPU-ready binary DIRECTLY from the SoA columns (no WKB
// parse) and that it equals the WKB transcode path.  Run: node gplod-loader/examples/node-gpu-direct.mjs
import fs from "node:fs";
import { init, GPLODSource, zoomToScale } from "../src/index.js";
import { toBinaryData, makeStyleLayers } from "../src/deckgl.js";

await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));
const S = "/private/tmp/claude-503/-Users-pranavsateesh-geoparquet-lod/6dd2da7a-1284-4bcb-a9fd-e5e623a9024c/scratchpad";
const src = await GPLODSource.fromBytes(fs.readFileSync(`${S}/soa.geoparquet`));
const bbox = src.bounds();
const scale = zoomToScale(11);

const gpu = src.query({ bbox, scale, attributes: ["cls"], gpu: true });   // GPU-direct (readSoa)
const wkb = src.query({ bbox, scale, attributes: ["cls"], gpu: false });  // WKB transcode

let ok = true;
const fail = (m) => { ok = false; console.log("  FAIL:", m); };
if (!gpu.gpuDirect) fail("gpu query did not take the SoA path");
if (wkb.gpuDirect) fail("wkb query took the SoA path");
if (gpu.count !== wkb.count) fail(`count ${gpu.count} != ${wkb.count}`);
if (gpu.geomColumn !== "geometry__soa") fail(`geomColumn ${gpu.geomColumn}`);

const a = gpu.binary.positions, b = wkb.binary.positions;
if (a.length !== b.length) fail(`positions len ${a.length} != ${b.length}`);
let maxerr = 0;
for (let i = 0; i < Math.min(a.length, b.length); i++) maxerr = Math.max(maxerr, Math.abs(a[i] - b[i]));
if (maxerr > 1e-9) fail(`GPU vs WKB positions max err ${maxerr}`);
for (let i = 0; i < gpu.binary.startIndices.length; i++)
  if (gpu.binary.startIndices[i] !== wkb.binary.startIndices[i]) { fail(`startIndices[${i}] differ`); break; }

// it plugs straight into the deck.gl binary adapter + the M3 style binding
const data = toBinaryData(gpu);
if (!(data.attributes.getPath.value instanceof Float64Array)) fail("toBinaryData getPath not Float64Array");
class L { constructor(p) { Object.assign(this, p); } }
const style = { layers: [{ id: "roads", type: "line", "source-layer": "roads",
  paint: { "line-color": ["match", ["get", "cls"], "road", "#e8442c", "#888"], "line-width": 2 } }] };
const layers = makeStyleLayers(style, gpu, { PathLayer: L, sourceLayer: "roads" });
if (layers.length !== 1) fail(`style → ${layers.length} layers`);
if (JSON.stringify(layers[0].getColor(0)) !== JSON.stringify([232, 68, 44, 255])) fail("style color accessor wrong");

console.log(`GPU-direct: ${gpu.count} feats, col '${gpu.geomColumn}', ${a.length / 2} verts == WKB path (err ${maxerr.toExponential(1)}), ` +
  `deck.gl binary + style bound — ${ok ? "PASS ✅" : "FAIL ❌"}`);
process.exit(ok ? 0 : 1);
