// End-to-end: the ENTIRE read path runs in WASM (parquet decode + geo_lod + rtree_scale
// descent + WKB->deck.gl transcode) on the real snappy winterthur GP-LOD file.
// Run:  node gplod-loader/examples/node-full-verify.cjs
const fs = require("fs");
const wasm = require("../crate/pkg-node/gplod_core.js");

const PATH = "/Users/pranavsateesh/Downloads/winterthur_lod.geoparquet";
const bytes = new Uint8Array(fs.readFileSync(PATH));
console.log(`Reading ${PATH} (${(bytes.length / 1e6).toFixed(1)} MB, snappy) fully in WASM\n`);

// 1. Parse Parquet footer + geo_lod metadata, in WASM.
const t0 = process.hrtime.bigint();
const file = new wasm.GpLodFile(bytes);
const glod = JSON.parse(file.geoLod);
console.log(`  GpLodFile: ${file.numRows} rows · geo_lod v${glod.version} · canonical_crs EPSG:${glod.canonical_crs.code}`);
console.log(`  geometric levels: ${glod.geometric_levels.map((g) => g.column).join(", ")}`);
console.log(`  selection bands : ${glod.selection_levels.length}   index: ${glod.indexes.map((i) => i.kind).join(",")}`);

// 2. Extract baked rtree_scale payload (footer-external blob) + build index — in WASM.
const payload = file.rtreeScalePayload();
const idx = new wasm.GpLodIndex(payload);
const t1 = process.hrtime.bigint();
console.log(`  rtree_scale: ${idx.num_items} leaves, ${idx.num_levels} levels  [load ${(Number(t1 - t0) / 1e6).toFixed(1)} ms]\n`);

// 3. Read the covering bbox (full extent) + decode columns in WASM.
const bbox = file.readBbox("bbox"); // flat [minx,miny,maxx,maxy,...]
let [minx, miny, maxx, maxy] = [Infinity, Infinity, -Infinity, -Infinity];
for (let i = 0; i < bbox.length; i += 4) {
  minx = Math.min(minx, bbox[i]); miny = Math.min(miny, bbox[i + 1]);
  maxx = Math.max(maxx, bbox[i + 2]); maxy = Math.max(maxy, bbox[i + 3]);
}

function scaleAt(z) { return 559082264.0287178 / 2 ** z; }
function geomColumnForScale(s) {
  for (const g of glod.geometric_levels) {
    if (g.applicable_range.min_scale <= s && s < g.applicable_range.max_scale) return g.column;
  }
  return glod.primary_column;
}

const expect = { 6: 849, 11: 2014, 14: 6600, 16: 6600 };
let pass = true;
console.log("  Query by zoom (fused space+scale descent over the whole extent):");
for (const z of [6, 11, 14, 16]) {
  const s = scaleAt(z);
  const rows = idx.query(minx, miny, maxx, maxy, s);
  const ok = rows.length === expect[z];
  pass = pass && ok;
  console.log(`    zoom ${String(z).padStart(2)} -> ${String(rows.length).padStart(5)} roads via '${geomColumnForScale(s)}'  (expect ${expect[z]}) ${ok ? "OK" : "MISMATCH"}`);
}

// 4. Full render path for zoom 6: decode the chosen geometry column in WASM, descend, transcode.
const s6 = scaleAt(6);
const col = geomColumnForScale(s6);
const wkbCol = file.readWkb(col);           // WASM parquet decode of just this column
const sel = idx.query(minx, miny, maxx, maxy, s6);
const pathBin = wasm.wkb_lines_to_path(wkbCol.buffer, wkbCol.offsets, sel);
console.log(`\n  Render zoom 6: decoded column '${col}', selected ${sel.length} rows,`);
console.log(`    PathLayer binary: ${pathBin.length} paths, ${pathBin.vertexCount} vertices ready for deck.gl`);

console.log(pass ? "\nFULL WASM PIPELINE PASSES ✅" : "\nFAILURES ❌");
process.exit(pass ? 0 : 1);
