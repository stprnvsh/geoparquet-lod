// Edge cases the line-only happy path missed (from the adversarial review):
//   - streaming numeric attributes (were utf8-only -> threw)
//   - GPLODCollection query/route without a bbox (was a crash -> route all shards)
//   - absent-attribute index alignment in the multi-shard merge (was silent corruption)
// Run:  node gplod-loader/examples/node-edge-verify.mjs
import fs from "node:fs";
import path from "node:path";
import { init, GPLODSource } from "../src/index.js";
import { GPLODStreamSource } from "../src/streaming.js";
import { GPLODCollection } from "../src/collection.js";
import { loadCatalogShards } from "../src/stac.js";

await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));
const FILE = "/Users/pranavsateesh/Downloads/winterthur_lod.geoparquet";
const DIR = "/Users/pranavsateesh/Downloads/winterthur_shards";
let pass = true;
const check = (name, ok, extra = "") => { pass = pass && ok; console.log(`  ${ok ? "OK " : "XX "} ${name}${extra ? "  — " + extra : ""}`); };

// 1) Streaming numeric attribute (num_lanes is float64 in winterthur).
{
  const bytes = new Uint8Array(fs.readFileSync(FILE));
  const ranged = async (s, e) => bytes.subarray(s, e);
  const stream = await GPLODStreamSource.open({ ranged, size: bytes.length });
  const full = (await GPLODSource.fromBytes(bytes)).bounds();
  const r = await stream.query({ bbox: full, zoom: 14, attribute: "num_lanes" });
  const a = r.attributes.num_lanes;
  check("streaming numeric attribute (num_lanes)", a instanceof Float64Array && a.length === r.count, `${a.length} values`);
}

// 2) + 3) Multi-shard: no-bbox routing + absent-attribute alignment.
{
  const catalog = JSON.parse(fs.readFileSync(path.join(DIR, "catalog.json")));
  const shards = await loadCatalogShards(catalog, { resolve: (h) => path.join(DIR, h) });
  const coll = new GPLODCollection(shards, { loader: async (p) => new Uint8Array(fs.readFileSync(p)) });

  check("route() with no bbox -> all shards", coll.route(undefined).length === shards.length);

  const noBbox = await coll.query({ zoom: 14, attributes: ["type"] });
  check("query() with no bbox -> full-extent count", noBbox.count === 6600, `${noBbox.count}`);

  const mixed = await coll.query({ bbox: [8.659, 47.452, 8.848, 47.545], zoom: 14, attributes: ["type", "does_not_exist"] });
  const aligned = mixed.attributes.type.length === mixed.count && mixed.attributes.does_not_exist.length === mixed.count;
  const nulls = mixed.attributes.does_not_exist.every((v) => v === null);
  check("absent attribute stays index-aligned (padded nulls)", aligned && nulls, `count=${mixed.count}`);
}

console.log(pass ? "\nEDGE CASES PASS ✅" : "\nFAILURES ❌");
process.exit(pass ? 0 : 1);
