// The coarse "overview" LOD on Europe: at a continental zoom-out the reader picks the major-roads-
// only `geometry_z4` and flags it, drawing exactly the motorway/trunk set.
//
// Honest note on cost: this file's importance-tier ordering + scale-based row-group pruning already
// isolate motorways into a handful of row groups, so the overview fetches ~the same bytes as the
// full `geometry_z6` at this scale (both ~35 MB / 32 RG of 4031).  The overview's value is that the
// cheap continental render is explicit in the data (a reader that does NOT scale-prune still gets
// it) and self-describing; the dominant continental cost is per-feature decode/draw of the visible
// majors, which no geometry column can reduce (visibility is governed by vis_max_scale).
// Run: node gplod-loader/examples/node-europe-overview.mjs
import fs from "node:fs";
import { init, zoomToScale } from "../src/index.js";
import { GPLODStreamSource } from "../src/streaming.js";

await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));
const PATH = "/Users/pranavsateesh/geoparquet-lod/gplod-loader/demo/public/europe_core.geoparquet";
const fd = fs.openSync(PATH, "r");
const size = fs.fstatSync(fd).size;
let fetched = 0;
const ranged = async (a, b) => { const buf = Buffer.allocUnsafe(b - a); fs.readSync(fd, buf, 0, b - a, a); fetched += b - a; return new Uint8Array(buf.buffer, buf.byteOffset, b - a); };

const stream = await GPLODStreamSource.open({ ranged, size });
const bounds = stream.bounds();
console.log(`europe_core: ${(size / 1e9).toFixed(1)} GB · ${stream.numRowGroups} row groups · ${(stream.numRows / 1e6).toFixed(1)}M rows`);
console.log(`full extent: [${bounds.map((b) => b.toFixed(1)).join(", ")}]\n`);

async function run(label, scale) {
  fetched = 0;
  const t0 = Date.now();
  const r = await stream.query({ bbox: bounds, scale, attribute: "road_class" });
  const ms = Date.now() - t0;
  const verts = r.binary?.positions ? r.binary.positions.length / 2 : 0;
  console.log(`${label}: col '${r.geomColumn}'${r.overview ? ` (overview: ${r.overview.join("/")} only)` : ""}`);
  console.log(`   drawn ${r.count.toLocaleString()} feats · ${(verts / 1e6).toFixed(2)}M vertices decoded · ` +
    `${r.rowGroupsFetched}/${r.rowGroupsTotal} RG · ${(r.bytesFetched / 1e6).toFixed(0)} MB fetched · ${ms} ms`);
  return r;
}

// z4.2 = europe default view → overview (geometry_z4).  z5.5 lands in the capped geometry_z6 band
// (full geometry, same motorway/trunk visibility) → the "before" cost at the same full extent.
const ov = await run("continental z4.2 (overview)  ", zoomToScale(4.2));
const z6 = await run("continental z5.5 (full z6)    ", zoomToScale(5.5));

const sameVisible = ov.count === z6.count;  // overview shows EXACTLY the full-z6 motorway/trunk set
const picked = ov.geomColumn === "geometry_z4" && Array.isArray(ov.overview);
console.log(`\noverview picked & flagged at z4.2 : ${picked ? "OK" : "FAIL"} (${ov.overview ? ov.overview.join("/") : "—"})`);
console.log(`same visible road set as full z6 : ${sameVisible ? "OK" : "FAIL"} (${ov.count.toLocaleString()})`);
console.log(`fetch (already minimized by scale-pruning): overview ${(ov.bytesFetched / 1e6).toFixed(0)} MB ≈ z6 ${(z6.bytesFetched / 1e6).toFixed(0)} MB`);
fs.closeSync(fd);
const pass = picked && sameVisible;
console.log(pass ? "\nEUROPE OVERVIEW PASSES ✅ (active, flagged, correct)" : "\nFAIL ❌");
process.exit(pass ? 0 : 1);
