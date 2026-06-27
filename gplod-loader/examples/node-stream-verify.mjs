// Byte-range streaming: prune row groups by footer stats, fetch only surviving spans,
// decode+select in WASM, and confirm the result matches the whole-file reference.
// Run:  node gplod-loader/examples/node-stream-verify.mjs
import fs from "node:fs";
import { init, GPLODSource } from "../src/index.js";
import { GPLODStreamSource } from "../src/streaming.js";

const PATH = "/Users/pranavsateesh/Downloads/winterthur_lod.geoparquet";
await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));

const fileBytes = new Uint8Array(fs.readFileSync(PATH));
const size = fileBytes.length;
let totalFetched = 0;
const ranged = async (start, end) => { totalFetched += end - start; return fileBytes.subarray(start, end); };

const stream = await GPLODStreamSource.open({ ranged, size });
const whole = await GPLODSource.fromBytes(fileBytes); // reference (whole file in memory)

console.log(`Streaming source: ${stream.numRowGroups} row groups, file ${(size / 1e6).toFixed(1)} MB`);
const hasStats = stream.plan.rowGroupBbox(0).length > 0;
console.log(`per-row-group bbox statistics present: ${hasStats}\n`);

function scaleAt(z) { return 559082264.0287178 / 2 ** z; }
const [mnx, mny, mxx, mxy] = whole.bounds();

const cases = [
  { name: "full extent  @z14", bbox: [mnx, mny, mxx, mxy], zoom: 14 },
  { name: "full extent  @z6 ", bbox: [mnx, mny, mxx, mxy], zoom: 6 },
  { name: "SE corner    @z14", bbox: [8.80, 47.46, 8.85, 47.51], zoom: 14 },
  { name: "tiny window  @z15", bbox: [8.72, 47.49, 8.75, 47.51], zoom: 15 },
];

let pass = true;
for (const c of cases) {
  const s = scaleAt(c.zoom);
  totalFetched = 0;
  const r = await stream.query({ bbox: c.bbox, scale: s, attribute: "type" });
  const refCount = whole.selectRows({ bbox: c.bbox, scale: s }).length;
  const ok = r.count === refCount && r.attributes.type.length === r.count;
  pass = pass && ok;
  const pct = ((r.bytesFetched / size) * 100).toFixed(0);
  console.log(
    `${c.name}: ${String(r.count).padStart(5)} feats (ref ${refCount}) ${ok ? "OK" : "MISMATCH"}  ` +
    `· fetched ${r.rowGroupsFetched}/${r.rowGroupsTotal} row groups, ${(r.bytesFetched / 1e6).toFixed(1)} MB (${pct}% of file) · col '${r.geomColumn}'`
  );
}

console.log(pass ? "\nBYTE-RANGE STREAMING PASSES ✅" : "\nFAILURES ❌");
process.exit(pass ? 0 : 1);
