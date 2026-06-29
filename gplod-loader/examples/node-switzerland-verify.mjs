// Whole-country test: stream the 50-shard Switzerland collection via GPLODCollection,
// each shard byte-range-streamed. Confirms routing + merge + that a country view never
// loads the whole 0.9 GB collection. Run: node examples/node-switzerland-verify.mjs
import fs from "node:fs";
import path from "node:path";
import { init } from "../src/index.js";
import { GPLODStreamSource } from "../src/streaming.js";
import { GPLODCollection } from "../src/collection.js";
import { loadCatalogShards } from "../src/stac.js";

await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));
const DIR = path.join(path.dirname(new URL(import.meta.url).pathname), "../demo/public/ch_shards");
const catalog = JSON.parse(fs.readFileSync(path.join(DIR, "catalog.json")));
const shards = await loadCatalogShards(catalog, { resolve: (h) => path.join(DIR, path.basename(h)) });

let totalDisk = 0;
for (const s of shards) totalDisk += fs.statSync(s.url).size;
console.log(`Switzerland collection: ${shards.length} shards · ${(totalDisk / 1e6).toFixed(0)} MB total on disk\n`);

// stream each shard via a local byte-range fetcher (in the browser this is HTTP Range)
const sourceFactory = (file) => {
  const ranged = async (a, b) => {
    const fd = fs.openSync(file, "r");
    const buf = Buffer.alloc(b - a);
    fs.readSync(fd, buf, 0, b - a, a);
    fs.closeSync(fd);
    return new Uint8Array(buf);
  };
  return GPLODStreamSource.open({ ranged, size: fs.statSync(file).size });
};
const coll = new GPLODCollection(shards, { sourceFactory });

function scaleAt(z) { return 559082264.0287178 / 2 ** z; }
const cases = [
  ["whole Switzerland  z8", [5.9, 45.8, 10.5, 47.8], 8],
  ["Zurich metro       z13", [8.4, 47.3, 8.7, 47.5], 13],
  ["Zurich centre      z16", [8.52, 47.36, 8.56, 47.39], 16],
  ["a few streets      z17", [8.535, 47.372, 8.545, 47.378], 17],
];
for (const [label, bbox, zoom] of cases) {
  const t = Date.now();
  const r = await coll.query({ bbox, zoom, attributes: ["road_class"] });
  console.log(
    `${label}: ${String(r.count).padStart(7)} drawn · ${r.shardsWithData}/${r.shardsTotal} shards w/data ` +
    `(${r.shardsRouted} routed) · ${(r.bytesFetched / 1e6).toFixed(1)} MB (${Math.round(r.bytesFetched / totalDisk * 100)}% of collection) · ${Date.now() - t}ms`
  );
}
console.log("\nThe browser never holds the 0.9 GB collection — each view streams only the shards it touches.");
