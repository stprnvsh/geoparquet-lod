// Multi-shard STAC routing + merge: query the 4-shard winterthur catalog and verify the
// merged counts equal the single-file reference (849/2014/6600 by zoom).
// Run:  node gplod-loader/examples/node-collection-verify.mjs
import fs from "node:fs";
import path from "node:path";
import { init } from "../src/index.js";
import { GPLODCollection } from "../src/collection.js";
import { loadCatalogShards } from "../src/stac.js";

const DIR = "/Users/pranavsateesh/Downloads/winterthur_shards";
await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));

const catalog = JSON.parse(fs.readFileSync(path.join(DIR, "catalog.json")));
const shards = await loadCatalogShards(catalog, { resolve: (href) => path.join(DIR, href) });
const loader = async (p) => new Uint8Array(fs.readFileSync(p));
const coll = new GPLODCollection(shards, { loader });

console.log(`Catalog: ${shards.length} shards`);
for (const s of shards) console.log(`  ${s.id}  bbox=[${s.bbox.map((v) => v.toFixed(3))}]`);

const FULL = [8.659, 47.452, 8.848, 47.545];
const expect = { 6: 849, 11: 2014, 14: 6600 };
let pass = true;
console.log("\nFull-extent query routed across all shards, merged:");
for (const zoom of [6, 11, 14]) {
  const r = await coll.query({ bbox: FULL, zoom, attributes: ["type"] });
  const ok = r.count === expect[zoom];
  pass = pass && ok && r.attributes.type.length === r.count;
  const hits = r.perShard.filter((p) => p.result.count > 0).map((p) => `${p.id}:${p.result.count}`).join("  ");
  console.log(`  zoom ${String(zoom).padStart(2)} -> merged ${String(r.count).padStart(5)} (expect ${expect[zoom]}) ${ok ? "OK" : "MISMATCH"}   [${hits}]`);
  console.log(`            binary: ${r.binary.length} paths, ${r.binary.positions.length / 2} verts; merged startIndices end=${r.binary.startIndices[r.binary.startIndices.length - 1]}`);
}

// Routing: a small SE-corner viewport should touch only some shards (network savings).
const SMALL = [8.80, 47.46, 8.85, 47.50];
const routed = coll.route(SMALL);
console.log(`\nViewport ${JSON.stringify(SMALL)} routes to ${routed.length}/${shards.length} shards: ${routed.map((s) => s.id).join(", ")}`);
const r = await coll.query({ bbox: SMALL, zoom: 14, attributes: ["type"] });
console.log(`  -> ${r.count} features from ${routed.length} shard(s) (other shards never fetched)`);
pass = pass && routed.length < shards.length;

console.log(pass ? "\nMULTI-SHARD ROUTER PASSES ✅" : "\nFAILURES ❌");
process.exit(pass ? 0 : 1);
