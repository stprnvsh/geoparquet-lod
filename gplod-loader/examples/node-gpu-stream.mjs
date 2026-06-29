// Streaming GPU-direct: the SoA path through the byte-range streaming reader — viewport row-group
// pruning + per-column fetch + LOD column per zoom, decoded straight to GPU binary (no WKB).
// Run: node gplod-loader/examples/node-gpu-stream.mjs
import fs from "node:fs";
import { init, GPLODSource, zoomToScale } from "../src/index.js";
import { GPLODStreamSource } from "../src/streaming.js";

await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));
const PATH = "/Users/pranavsateesh/geoparquet-lod/gplod-loader/demo/public/gpu_stream.geoparquet";
const fd = fs.openSync(PATH, "r");
const size = fs.fstatSync(fd).size;
let fetched = 0;
const ranged = async (a, b) => { const buf = Buffer.allocUnsafe(b - a); fs.readSync(fd, buf, 0, b - a, a); fetched += b - a; return new Uint8Array(buf.buffer, buf.byteOffset, b - a); };

const stream = await GPLODStreamSource.open({ ranged, size });
console.log(`opened ${(size / 1e6).toFixed(0)} MB · ${stream.numRowGroups} row groups\n`);

const cases = [
  { name: "region z8 ", bbox: [8.0, 47.0, 9.2, 47.7], zoom: 8 },
  { name: "city   z11", bbox: [8.45, 47.30, 8.65, 47.45], zoom: 11 },
  { name: "streets z14", bbox: [8.52, 47.36, 8.56, 47.39], zoom: 14 },
];
let pass = true;
for (const c of cases) {
  fetched = 0;
  const r = await stream.query({ bbox: c.bbox, zoom: c.zoom, attribute: "road_class" });
  const pct = ((r.bytesFetched / size) * 100).toFixed(2);
  const ok = r.gpuDirect && r.geomColumn.endsWith("__soa") && r.count > 0 && r.rowGroupsFetched < r.rowGroupsTotal;
  pass = pass && ok;
  console.log(`${c.name}: ${String(r.count).padStart(6)} feats · col '${r.geomColumn}' · gpuDirect=${r.gpuDirect} · ` +
    `${r.rowGroupsFetched}/${r.rowGroupsTotal} RG · ${(r.bytesFetched / 1e6).toFixed(1)} MB (${pct}%) ${ok ? "OK" : "FAIL"}`);
}

// correctness: streaming-SoA == whole-file WKB for the same viewport
const whole = await GPLODSource.fromBytes(fs.readFileSync(PATH));
const bbox = [8.45, 47.30, 8.65, 47.45], scale = zoomToScale(11);
const sg = await stream.query({ bbox, scale });
const wk = whole.query({ bbox, scale, gpu: false });
let maxerr = 0;
const n = Math.min(sg.binary.positions.length, wk.binary.positions.length);
for (let i = 0; i < n; i++) maxerr = Math.max(maxerr, Math.abs(sg.binary.positions[i] - wk.binary.positions[i]));
const ceq = sg.count === wk.count && sg.binary.positions.length === wk.binary.positions.length && maxerr < 1e-9;
pass = pass && ceq;
console.log(`\ncorrectness: streaming-SoA ${sg.count} feats == whole-file WKB ${wk.count} feats, max err ${maxerr.toExponential(1)} ${ceq ? "OK" : "FAIL"}`);
fs.closeSync(fd);
console.log(pass ? "\nSTREAMING GPU-DIRECT PASSES ✅ (viewport pruning + LOD + SoA → GPU, no WKB)" : "\nFAIL ❌");
process.exit(pass ? 0 : 1);
