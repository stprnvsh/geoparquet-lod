// Verify the 4-LOD out-of-core file: correct geometry-LOD column per zoom, tier-gated
// visibility (continent shows only motorway/trunk), and streaming == whole-file reference.
// Run:  node gplod-loader/examples/node-europe-verify.mjs [path]
import fs from "node:fs";
import { init, GPLODSource } from "../src/index.js";
import { GPLODStreamSource } from "../src/streaming.js";

const PATH = process.argv[2] ||
  "/private/tmp/claude-503/-Users-pranavsateesh-geoparquet-lod/6dd2da7a-1284-4bcb-a9fd-e5e623a9024c/scratchpad/test.geoparquet";
await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));

const fileBytes = new Uint8Array(fs.readFileSync(PATH));
const size = fileBytes.length;
let fetched = 0;
const ranged = async (s, e) => { fetched += e - s; return fileBytes.subarray(s, e); };

const stream = await GPLODStreamSource.open({ ranged, size });
const whole = await GPLODSource.fromBytes(fileBytes);
const [mnx, mny, mxx, mxy] = whole.bounds();
const scaleAt = (z) => 559082264.0287178 / 2 ** z;
const HIGH = new Set(["motorway", "trunk"]);

console.log(`file ${(size / 1e6).toFixed(0)} MB · ${stream.numRowGroups} row groups · bounds [${mnx.toFixed(1)},${mny.toFixed(1)} ${mxx.toFixed(1)},${mxy.toFixed(1)}]\n`);

const cases = [
  { name: "continent  z4 ", bbox: [mnx, mny, mxx, mxy], zoom: 4,  wantCol: "geometry_z6" },
  { name: "country    z7 ", bbox: [mnx, mny, mxx, mxy], zoom: 7,  wantCol: "geometry_z10" },
  { name: "region     z11", bbox: [9.5, 48.5, 12.0, 50.0], zoom: 11, wantCol: "geometry_z13" },
  { name: "metro      z14", bbox: [11.4, 48.0, 11.8, 48.3], zoom: 14, wantCol: "geometry" },
];

let pass = true;
for (const c of cases) {
  const s = scaleAt(c.zoom);
  fetched = 0;
  const r = await stream.query({ bbox: c.bbox, scale: s, attribute: "road_class" });
  const refRows = whole.selectRows({ bbox: c.bbox, scale: s });
  const refCount = refRows.length;
  // tier check: at continent scale, every visible class must be motorway/trunk
  const classes = r.attributes.road_class || [];
  const offTier = c.zoom <= 4 ? classes.filter((v) => !HIGH.has(v)).length : 0;
  const colOk = r.geomColumn === c.wantCol;
  const cntOk = r.count === refCount;
  const ok = colOk && cntOk && offTier === 0;
  pass = pass && ok;
  const pct = ((r.bytesFetched / size) * 100).toFixed(2);
  console.log(
    `${c.name}: ${String(r.count).padStart(6)} feats (ref ${refCount}) ${cntOk ? "=" : "≠"}  col '${r.geomColumn}'${colOk ? "" : ` ✗want ${c.wantCol}`}` +
    `${c.zoom <= 4 ? `  off-tier=${offTier}` : ""}  · ${r.rowGroupsFetched}/${r.rowGroupsTotal} RG, ${(r.bytesFetched / 1e6).toFixed(1)} MB (${pct}%) ${ok ? "OK" : "FAIL"}`
  );
}
console.log(pass ? "\n4-LOD READ PATH PASSES ✅" : "\nFAILURES ❌");
process.exit(pass ? 0 : 1);
