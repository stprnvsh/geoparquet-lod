// Streaming v2 verification: parallel bounded range fetches, cross-query LRU byte cache,
// AbortSignal, and tile_pyramid-directory row-group pruning — all checked against the
// whole-file reference.
// Run:  node gplod-loader/examples/node-stream-cache-verify.mjs [file] [attribute]
import fs from "node:fs";
import { init, GPLODSource, zoomToScale } from "../src/index.js";
import { GPLODStreamSource } from "../src/streaming.js";

const PATH = process.argv[2] || new URL("../demo/public/winterthur_lod.geoparquet", import.meta.url).pathname;
const ATTR = process.argv[3] || "type";
await init(fs.readFileSync(new URL("../crate/pkg-web/gplod_core_bg.wasm", import.meta.url)));

const fileBytes = new Uint8Array(fs.readFileSync(PATH));
const size = fileBytes.length;

// Instrumented ranged fetcher: counts requests + concurrent in-flight, honours `signal`,
// optionally delays (to make parallelism observable).
function makeRanged({ delayMs = 0 } = {}) {
  const stats = { requests: 0, inflight: 0, maxInflight: 0 };
  const ranged = async (start, end, signal) => {
    stats.requests += 1;
    stats.inflight += 1;
    stats.maxInflight = Math.max(stats.maxInflight, stats.inflight);
    try {
      if (delayMs) await new Promise((res) => setTimeout(res, delayMs));
      if (signal?.aborted) throw new DOMException("The operation was aborted.", "AbortError");
      return fileBytes.subarray(start, end);
    } finally {
      stats.inflight -= 1;
    }
  };
  return { ranged, stats };
}

let pass = true;
const check = (name, ok, detail = "") => {
  pass = pass && ok;
  console.log(`${ok ? "  ok " : "FAIL "} ${name}${detail ? `  · ${detail}` : ""}`);
};

const whole = await GPLODSource.fromBytes(fileBytes); // reference (whole file in memory)
const [mnx, mny, mxx, mxy] = whole.bounds();
const mx = (mnx + mxx) / 2, my = (mny + mxy) / 2;

// ── 1. parity + cache reuse ─────────────────────────────────────────────────
console.log(`\nfile: ${PATH.split("/").pop()} (${(size / 1e6).toFixed(1)} MB)`);
{
  const { ranged } = makeRanged();
  const src = await GPLODStreamSource.open({ ranged, size });
  const cases = [
    { name: "full extent @z14", bbox: [mnx, mny, mxx, mxy], zoom: 14 },
    { name: "full extent @z6 ", bbox: [mnx, mny, mxx, mxy], zoom: 6 },
    { name: "SE quadrant @z14", bbox: [mx, mny, mxx, my], zoom: 14 },
  ];
  for (const c of cases) {
    const s = zoomToScale(c.zoom);
    const r = await src.query({ bbox: c.bbox, scale: s, attribute: ATTR });
    const ref = whole.selectRows({ bbox: c.bbox, scale: s }).length;
    check(`parity ${c.name}`, r.count === ref && (r.attributes[ATTR]?.length ?? 0) === r.count,
      `${r.count} feats (ref ${ref}) · ${r.requests} reqs · ${(r.bytesFetched / 1e6).toFixed(2)} MB · pruned via ${r.pruning}`);
  }
  // repeat the first query — every chunk must come from the LRU, zero network
  const s0 = zoomToScale(cases[0].zoom);
  const r1 = await src.query({ bbox: cases[0].bbox, scale: s0, attribute: ATTR });
  const ref0 = whole.selectRows({ bbox: cases[0].bbox, scale: s0 }).length;
  check("cache: repeat query fetches 0 bytes",
    r1.bytesFetched === 0 && r1.requests === 0 && r1.bytesCached > 0 && r1.count === ref0,
    `${(r1.bytesCached / 1e6).toFixed(2)} MB served from cache`);
}

// ── 2. prefetch warms the cache (current + next finer LOD) ──────────────────
{
  const { ranged } = makeRanged();
  const src = await GPLODStreamSource.open({ ranged, size });
  const box = [mnx, mny, mx, my];
  const pf = await src.prefetch({ bbox: box, zoom: 6, attribute: ATTR });
  const r = await src.query({ bbox: box, zoom: 6, attribute: ATTR });
  check("prefetch: current-LOD query served from cache", r.bytesFetched === 0 && r.requests === 0,
    `warmed ${pf.chunks} chunks · ${(pf.bytesFetched / 1e6).toFixed(2)} MB · ${pf.scales.length} LOD(s)`);
  if (pf.scales.length > 1) {
    const r2 = await src.query({ bbox: box, scale: pf.scales[1], attribute: ATTR });
    check("prefetch: next-finer-LOD query served from cache", r2.bytesFetched === 0 && r2.requests === 0,
      `finer col '${r2.geomColumn}'`);
  } else {
    console.log("  (no finer LOD band below z6 in this file — next-LOD check skipped)");
  }
}

// ── 3. bounded parallel fetches ─────────────────────────────────────────────
{
  const { ranged, stats } = makeRanged({ delayMs: 4 });
  const src = await GPLODStreamSource.open({ ranged, size, concurrency: 4 });
  stats.maxInflight = 0; // ignore the two bootstrap fetches
  const r = await src.query({ bbox: [mnx, mny, mxx, mxy], zoom: 14, attribute: ATTR });
  check("parallel: >1 range fetch in flight", r.requests <= 1 || stats.maxInflight > 1, `max in-flight ${stats.maxInflight} of ${r.requests} reqs`);
  check("parallel: capped at `concurrency`", stats.maxInflight <= 4, `cap 4`);
}

// ── 4. AbortSignal ──────────────────────────────────────────────────────────
{
  const { ranged } = makeRanged({ delayMs: 20 });
  const src = await GPLODStreamSource.open({ ranged, size });
  const ctl = new AbortController();
  setTimeout(() => ctl.abort(), 5); // abort while range fetches are in flight
  let err = null;
  try {
    await src.query({ bbox: [mnx, mny, mxx, mxy], zoom: 14, attribute: ATTR, signal: ctl.signal });
  } catch (e) { err = e; }
  check("abort: query rejects with AbortError", err?.name === "AbortError", String(err));
}

// ── 5. tile_pyramid directory pruning (when the file carries one) ───────────
{
  const { ranged } = makeRanged();
  const src = await GPLODStreamSource.open({ ranged, size });
  const td = src.geoLod.tiles;
  if (!td) {
    console.log("  (file has no tile_pyramid directory — section skipped)");
  } else {
    console.log(`  tile directory: z${td.minzoom}–${td.maxzoom}, ${td.entries} entries`);
    const boxes = [
      [mnx, mny, mxx, mxy],
      [mnx, mny, mx, my],
      [mx - (mxx - mnx) / 8, my - (mxy - mny) / 8, mx + (mxx - mnx) / 8, my + (mxy - mny) / 8],
    ];
    const zooms = [];
    for (let z = td.minzoom; z < td.maxzoom; z++) zooms.push(z, z + 0.4);
    let agree = 0, total = 0;
    for (const bbox of boxes) {
      for (const zoom of zooms) {
        const s = zoomToScale(zoom);
        const stats = { bytesFetched: 0, requests: 0 };
        const viaTiles = await src._tileCandidates(bbox, s, undefined, stats);
        const viaScan = src.pruneRowGroups(bbox, s);
        total += 1;
        if (viaTiles && viaTiles.join(",") === viaScan.join(",")) agree += 1;
      }
    }
    check("tiles: directory pruning == stats-scan pruning", agree === total, `${agree}/${total} viewport×zoom cases`);
    const zin = Math.min(td.minzoom + 1, td.maxzoom);
    const rIn = await src.query({ bbox: boxes[1], zoom: zin, attribute: ATTR });
    const refIn = whole.selectRows({ bbox: boxes[1], scale: zoomToScale(zin) }).length;
    check("tiles: query parity (directory path)", rIn.pruning === "tile_pyramid" && rIn.count === refIn,
      `${rIn.count} feats (ref ${refIn}) via ${rIn.pruning}`);
    const rOut = await src.query({ bbox: boxes[2], zoom: td.maxzoom + 3, attribute: ATTR });
    const refOut = whole.selectRows({ bbox: boxes[2], scale: zoomToScale(td.maxzoom + 3) }).length;
    check("tiles: beyond maxzoom falls back to stats scan", rOut.pruning === "stats_scan" && rOut.count === refOut,
      `${rOut.count} feats (ref ${refOut}) via ${rOut.pruning}`);
  }
}

console.log(pass ? "\nSTREAMING V2 (parallel + cache + abort + tiles) PASSES ✅" : "\nFAILURES ❌");
process.exit(pass ? 0 : 1);
