// Verify the WASM core against the REAL winterthur GP-LOD file's baked index.
// Run:  node gplod-loader/examples/node-core-verify.cjs
const fs = require("fs");
const path = require("path");
const wasm = require("../crate/pkg-node/gplod_core.js");

const td = path.join(__dirname, "../crate/testdata");
const manifest = JSON.parse(fs.readFileSync(path.join(td, "manifest.json")));
const rtree = new Uint8Array(fs.readFileSync(path.join(td, "rtree.bin")));
const wkb = new Uint8Array(fs.readFileSync(path.join(td, "geom.wkb")));
const offsets = new Uint32Array(fs.readFileSync(path.join(td, "geom.offsets")).buffer);

console.log("WASM GpLodIndex over the baked rtree_scale (no runtime index build):\n");
const idx = new wasm.GpLodIndex(rtree);
console.log(`  num_items = ${idx.num_items}   num_levels = ${idx.num_levels}   (file has ${manifest.num_rows} rows)\n`);

const [minx, miny, maxx, maxy] = manifest.bbox;
let allPass = true;
for (const tcase of manifest.tests) {
  const t0 = process.hrtime.bigint();
  const rows = idx.query(minx, miny, maxx, maxy, tcase.scale);
  const t1 = process.hrtime.bigint();
  const us = Number(t1 - t0) / 1000;
  const ok = rows.length === tcase.expect;
  allPass = allPass && ok;
  console.log(
    `  zoom ${String(tcase.zoom).padStart(2)}  1:${Math.round(tcase.scale).toLocaleString().padStart(13)}` +
    `  -> ${String(rows.length).padStart(5)} rows  (expect ${tcase.expect})  ${ok ? "OK" : "MISMATCH"}  [${us.toFixed(0)}µs descent]`
  );
}

// Transcode the selected lines (zoom 6 -> highways) to PathLayer binary, in WASM.
const zoom6 = manifest.tests[0];
const sel = idx.query(minx, miny, maxx, maxy, zoom6.scale);
const t0 = process.hrtime.bigint();
const pathBin = wasm.wkb_lines_to_path(wkb, offsets, sel);
const t1 = process.hrtime.bigint();
console.log(
  `\nTranscode zoom 6 selection -> PathLayer binary: ${pathBin.length} paths, ` +
  `${pathBin.vertexCount} vertices, positions=${pathBin.positions.length} floats, ` +
  `startIndices=${pathBin.startIndices.length}  [${(Number(t1 - t0) / 1000).toFixed(0)}µs]`
);
const sane = pathBin.startIndices.length === sel.length + 1 &&
  pathBin.startIndices[pathBin.startIndices.length - 1] === pathBin.vertexCount;
console.log("  startIndices well-formed:", sane);

console.log(allPass && sane ? "\nALL CHECKS PASS ✅" : "\nFAILURES ❌");
process.exit(allPass && sane ? 0 : 1);
