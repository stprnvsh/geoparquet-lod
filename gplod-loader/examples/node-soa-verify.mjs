// M2 reader — verify the WASM crate decodes a GeoArrow SoA column straight into GPU-ready binary
// (interleaved positions + deck.gl startIndices) with NO WKB parse, matching the geometry.
// Run:  node gplod-loader/examples/node-soa-verify.mjs
import fs from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const wasm = require("../crate/pkg-node/gplod_core.js");

const S = "/private/tmp/claude-503/-Users-pranavsateesh-geoparquet-lod/6dd2da7a-1284-4bcb-a9fd-e5e623a9024c/scratchpad";
const bytes = new Uint8Array(fs.readFileSync(`${S}/soa.geoparquet`));
const expected = JSON.parse(fs.readFileSync(`${S}/soa_expected.json`, "utf8"));

const file = new wasm.GpLodFile(bytes);
const soa = file.readSoa("geometry__soa");          // <-- the GPU-direct path, no WKB
const pos = Array.from(soa.positions);
const starts = Array.from(soa.startIndices);

let ok = true;
const fail = (m) => { ok = false; console.log("  FAIL:", m); };

if (soa.kind !== 3) fail(`kind=${soa.kind}, want 3 (line)`);
if (pos.length !== expected.positions.length) fail(`positions len ${pos.length} != ${expected.positions.length}`);
if (starts.length !== expected.startIndices.length) fail(`startIndices len ${starts.length} != ${expected.startIndices.length}`);
let maxerr = 0;
for (let i = 0; i < Math.min(pos.length, expected.positions.length); i++)
  maxerr = Math.max(maxerr, Math.abs(pos[i] - expected.positions[i]));
if (maxerr > 1e-9) fail(`positions max abs error ${maxerr}`);
for (let i = 0; i < Math.min(starts.length, expected.startIndices.length); i++)
  if (starts[i] !== expected.startIndices[i]) { fail(`startIndices[${i}] ${starts[i]} != ${expected.startIndices[i]}`); break; }

console.log(`SoA → GPU binary: ${expected.startIndices.length - 1} features, ${pos.length / 2} verts, ` +
  `max coord err ${maxerr.toExponential(1)} — ${ok ? "PASS ✅ (deck.gl-ready, no WKB parse)" : "FAIL ❌"}`);
process.exit(ok ? 0 : 1);
