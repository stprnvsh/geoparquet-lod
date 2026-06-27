// Exercise the full JS package (GPLODSource over the web-target WASM) in Node.
// Run:  node gplod-loader/examples/node-js-layer.mjs
import fs from "node:fs";
import { init, GPLODSource, zoomToScale } from "../src/index.js";

// In Node we hand the web-target WASM its bytes directly (browsers auto-resolve the URL).
await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));

const bytes = fs.readFileSync("/Users/pranavsateesh/Downloads/winterthur_lod.geoparquet");
const src = await GPLODSource.fromBytes(bytes);

console.log(`GPLODSource: ${src.numRows} rows · geometryType=${src.geometryType} · bounds=${src.bounds().map((v) => v.toFixed(3))}`);
console.log(`geometric levels: ${(src.geoLod.geometric_levels || []).map((g) => g.column).join(", ")}\n`);

const expect = { 6: 849, 11: 2014, 14: 6600, 16: 6600 };
let pass = true;
for (const zoom of [6, 11, 14, 16]) {
  const r = src.query({ zoom, attributes: ["type"] });
  const ok = r.count === expect[zoom];
  pass = pass && ok;
  const sampleType = r.attributes.type[0];
  console.log(
    `zoom ${String(zoom).padStart(2)}  1:${Math.round(zoomToScale(zoom)).toLocaleString().padStart(13)}  ` +
    `-> ${String(r.count).padStart(5)} ${r.geometryType}s via '${r.geomColumn}'  ` +
    `binary: ${r.binary.length} paths / ${r.binary.positions.length / 2} verts · attr.type[0]='${sampleType}'  ` +
    `${ok ? "OK" : "MISMATCH"}`
  );
}

// Show the deck.gl binary shape (what you hand a PathLayer)
const r6 = src.query({ zoom: 6, attributes: ["type"] });
console.log(`\ndeck.gl PathLayer data = { length: ${r6.binary.length}, startIndices: Uint32Array(${r6.binary.startIndices.length}), attributes: { getPath: { value: Float64Array(${r6.binary.positions.length}), size: 2 } } }`);

console.log(pass ? "\nJS PACKAGE PASSES ✅" : "\nFAILURES ❌");
process.exit(pass ? 0 : 1);
