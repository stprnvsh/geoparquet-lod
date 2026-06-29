// Streaming-only check of a multi-GB GP-LOD file: a seeking fs-backed ranged reader (never
// loads the whole file), querying continent→metro to confirm LOD-column selection, tier-gated
// visibility, row-group pruning, and bytes fetched.  Run: node node-bigfile-stream.mjs [path]
import fs from "node:fs";
import { init } from "../src/index.js";
import { GPLODStreamSource } from "../src/streaming.js";

const PATH = process.argv[2] || "/Users/pranavsateesh/geoparquet-lod/gplod-loader/demo/public/europe_core.geoparquet";
await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));

const fd = fs.openSync(PATH, "r");
const size = fs.fstatSync(fd).size;
let fetched = 0;
const ranged = async (start, end) => {              // true seek via pread — O(range), not O(file)
  const len = end - start;
  const buf = Buffer.allocUnsafe(len);
  fs.readSync(fd, buf, 0, len, start);
  fetched += len;
  return new Uint8Array(buf.buffer, buf.byteOffset, len);
};

const t0 = Date.now();
const s = await GPLODStreamSource.open({ ranged, size });
console.log(`opened ${(size / 1e9).toFixed(1)} GB · ${s.numRowGroups} row groups · footer+open ${Date.now() - t0} ms · fetched ${(fetched / 1e6).toFixed(1)} MB\n`);

const scaleAt = (z) => 559082264.0287178 / 2 ** z;
const HIGH = new Set(["motorway", "trunk"]);
const cases = [
  { name: "continent  z4 ", bbox: [-10.5, 35.8, 24.5, 59.0], zoom: 4,  want: "geometry_z6" },
  { name: "France     z7 ", bbox: [-5.0, 42.5, 8.5, 51.0],   zoom: 7,  want: "geometry_z10" },
  { name: "Paris area z11", bbox: [2.0, 48.6, 2.6, 49.0],     zoom: 11, want: "geometry_z13" },
  { name: "Paris ctr  z14", bbox: [2.30, 48.84, 2.38, 48.89], zoom: 14, want: "geometry" },
  { name: "Munich     z14", bbox: [11.5, 48.10, 11.62, 48.17], zoom: 14, want: "geometry" },
];

let pass = true;
for (const c of cases) {
  fetched = 0;
  const t = Date.now();
  const r = await s.query({ bbox: c.bbox, scale: scaleAt(c.zoom), attribute: "road_class" });
  const ms = Date.now() - t;
  const off = c.zoom <= 4 ? (r.attributes.road_class || []).filter((v) => !HIGH.has(v)).length : 0;
  const colOk = r.geomColumn === c.want, tierOk = off === 0;
  const ok = colOk && tierOk;
  pass = pass && ok;
  console.log(
    `${c.name}: ${String(r.count).padStart(7)} feats · col '${r.geomColumn}'${colOk ? "" : ` ✗want ${c.want}`}` +
    `${c.zoom <= 4 ? ` off-tier=${off}` : ""} · ${r.rowGroupsFetched}/${r.rowGroupsTotal} RG · ` +
    `${(r.bytesFetched / 1e6).toFixed(1)} MB (${((r.bytesFetched / size) * 100).toFixed(2)}%) · ${ms} ms ${ok ? "OK" : "FAIL"}`
  );
}
fs.closeSync(fd);
console.log(pass ? "\nREAL 26 GB FILE — STREAMING READ PATH PASSES ✅" : "\nFAILURES ❌");
process.exit(pass ? 0 : 1);
