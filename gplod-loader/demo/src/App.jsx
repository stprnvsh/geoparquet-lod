import React, { useEffect, useRef, useState } from "react";
import DeckGL from "@deck.gl/react";
import { WebMercatorViewport } from "@deck.gl/core";
import { PathLayer, ScatterplotLayer, SolidPolygonLayer } from "@deck.gl/layers";
import { Map } from "react-map-gl/maplibre";
import "maplibre-gl/dist/maplibre-gl.css";
import { zoomToScale, GPLODSource } from "geoparquet-lod-loader";
import { GPLODStreamSource } from "geoparquet-lod-loader/streaming";
import { makeDeckLayer } from "geoparquet-lod-loader/deckgl";

const BASEMAP = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";

// Big multi-GB files are served by a true-seeking range server (range-server.mjs, :8787) —
// what S3/nginx/a CDN give you in production.  The Vite dev server reads ranges sequentially
// from byte 0, so a request near the end of a 26 GB file takes minutes; the range server
// seeks (pread) and answers any range in ~ms.  Small SUMO files stay on Vite (relative URLs).
const BIG = "http://localhost:8787";

// Every dataset is ONE GeoParquet-LOD file streamed by byte-range over HTTP.  All of them now
// carry GeoArrow SoA columns, so the CPU/GPU toggle (top-right) works on every one: CPU = WKB
// transcode, GPU = decode the SoA column straight to GPU binary, both with the same viewport
// pruning + per-zoom LOD.  `gpu_demo` (mode:"gpu") is the one whole-file (GPLODSource) example.
const DATASETS = {
  switzerland: { label: "🇨🇭 Switzerland — Overture roads (single file)", url: `${BIG}/switzerland.geoparquet`, field: "road_class", scheme: "overture", view: { longitude: 8.54, latitude: 47.37, zoom: 11 } },
  germany:     { label: "🇩🇪 Germany — Overture roads (single file)",     url: `${BIG}/germany.geoparquet`,     field: "road_class", scheme: "overture", view: { longitude: 11.58, latitude: 48.14, zoom: 11 } },
  europe_core: { label: "🇪🇺 Europe (W/Central) — Overture roads (single file)", url: `${BIG}/europe_core.geoparquet`, field: "road_class", scheme: "overture", view: { longitude: 6.0, latitude: 48.5, zoom: 4.2 } },
  barcelona:   { label: "🇪🇸 Barcelona — SUMO network (single file)",      url: "/barcelona_lod.geoparquet", field: "type", scheme: "sumo", view: { longitude: 2.17, latitude: 41.39, zoom: 12 } },
  winterthur:  { label: "🇨🇭 Winterthur — SUMO network (single file)",     url: "/winterthur_lod.geoparquet", field: "type", scheme: "sumo", view: { longitude: 8.73, latitude: 47.50, zoom: 13 } },
  gpu_demo:    { label: "🔬 Zürich — whole-file mode (GPLODSource)",        url: "/gpu_demo.geoparquet", field: "road_class", scheme: "overture", view: { longitude: 8.54, latitude: 47.37, zoom: 12 }, mode: "gpu" },
};

const SCHEMES = {
  overture: { high: new Set(["motorway", "trunk", "primary"]), medium: new Set(["secondary", "tertiary"]) },
  sumo: {
    high: new Set(["highway.motorway", "highway.motorway_link", "highway.trunk", "highway.trunk_link", "highway.primary", "highway.primary_link"]),
    medium: new Set(["highway.secondary", "highway.secondary_link", "highway.tertiary", "highway.tertiary_link"]),
  },
};
const colorFn = (scheme, field, r) => (i) => {
  const { high, medium } = SCHEMES[scheme];
  const v = r.attributes[field] ? r.attributes[field][i] : null;
  if (high.has(v)) return [232, 68, 44];
  if (medium.has(v)) return [240, 160, 32];
  return [120, 200, 140];
};
const widthFn = (scheme, field, r) => (i) => {
  const { high, medium } = SCHEMES[scheme];
  const v = r.attributes[field] ? r.attributes[field][i] : null;
  return high.has(v) ? 2.4 : medium.has(v) ? 1.3 : 0.6;
};

const initialId = (window.location.hash.slice(1) in DATASETS) ? window.location.hash.slice(1) : "switzerland";

export default function App() {
  const [dsId, setDsId] = useState(initialId);
  const [src, setSrc] = useState(null);
  const [err, setErr] = useState(null);
  const [size, setSize] = useState({ width: window.innerWidth, height: window.innerHeight });
  const [viewState, setViewState] = useState({ ...DATASETS[initialId].view, pitch: 0, bearing: 0 });
  const [render, setRender] = useState(null);
  const [busy, setBusy] = useState(false);
  const [gpuMode, setGpuMode] = useState(true);   // GPU (SoA) vs CPU (WKB transcode)
  const loadId = useRef(0);

  useEffect(() => {
    const onR = () => setSize({ width: window.innerWidth, height: window.innerHeight });
    window.addEventListener("resize", onR);
    return () => window.removeEventListener("resize", onR);
  }, []);

  useEffect(() => {
    const id = ++loadId.current;
    window.location.hash = dsId;
    setSrc(null); setRender(null); setErr(null);
    const ds = DATASETS[dsId];
    setViewState((v) => ({ ...v, ...ds.view }));
    // GPU-direct datasets load whole-file (GPLODSource) and decode SoA columns straight to GPU
    // binary; the big single files stream by byte-range (GPLODStreamSource).
    const loader = ds.mode === "gpu" ? GPLODSource.fromUrl(ds.url) : GPLODStreamSource.fromUrl(ds.url);
    loader
      .then((s) => { if (loadId.current === id) setSrc({ source: s, ds, gpu: ds.mode === "gpu", rows: s.numRows, bytes: s.size || 0 }); })
      .catch((e) => { if (loadId.current === id) setErr(String(e)); });
  }, [dsId]);

  useEffect(() => {
    if (!src) return;
    let cancelled = false;
    setBusy(true);
    const ctl = new AbortController(); // stale in-flight range fetches die when the view moves on
    const h = setTimeout(async () => {
      const vp = new WebMercatorViewport({ ...viewState, width: size.width, height: size.height });
      const [minx, miny, maxx, maxy] = vp.getBounds();
      // Query a padded viewport (PAD× each half-axis): small pans land on already-drawn
      // geometry instead of an empty map while the next query streams in.
      const PAD = 1.25;
      const cx = (minx + maxx) / 2, cy = (miny + maxy) / 2;
      const hw = ((maxx - minx) / 2) * PAD, hh = ((maxy - miny) / 2) * PAD;
      const bbox = [cx - hw, cy - hh, cx + hw, cy + hh];
      try {
        const result = await (src.gpu
          ? src.source.query({ bbox, zoom: viewState.zoom, attributes: [src.ds.field], gpu: gpuMode })
          : src.source.query({ bbox, zoom: viewState.zoom, attribute: src.ds.field, gpu: gpuMode, signal: ctl.signal }));
        if (cancelled) return;
        const layer = result.count > 0
          ? makeDeckLayer(result, { PathLayer, ScatterplotLayer, SolidPolygonLayer, id: "d", color: colorFn(src.ds.scheme, src.ds.field, result), getWidth: widthFn(src.ds.scheme, src.ds.field, result) })
          : null;
        setRender({ layer, result });
        // Idle prefetch: warm the byte cache for this padded view at the NEXT finer LOD too,
        // so zooming in renders from memory. Aborted the moment the view moves on.
        if (!src.gpu && src.source.prefetch) {
          src.source.prefetch({ bbox, zoom: viewState.zoom, attribute: src.ds.field, gpu: gpuMode, signal: ctl.signal }).catch(() => {});
        }
      } catch (e) { if (!cancelled && e?.name !== "AbortError") setErr(String(e)); }
      finally { if (!cancelled) setBusy(false); }
    }, 160);
    return () => { cancelled = true; clearTimeout(h); ctl.abort(); };
  }, [src, viewState, size, gpuMode]);

  return (
    <>
      <DeckGL viewState={viewState} controller onViewStateChange={(e) => setViewState(e.viewState)} layers={render?.layer ? [render.layer] : []} style={{ position: "absolute", inset: 0 }}>
        <Map mapStyle={BASEMAP} />
      </DeckGL>
      <div style={{ position: "absolute", top: 14, right: 14, zIndex: 2, display: "flex", gap: 8 }}>
        <div style={{ display: "flex", border: "1px solid #2a2f3a", borderRadius: 8, overflow: "hidden", font: "12px ui-monospace,monospace" }}>
          {[["gpu", "⚡ GPU", true], ["cpu", "CPU", false]].map(([k, lbl, val]) => (
            <button key={k} onClick={() => setGpuMode(val)}
              title={val ? "GeoArrow SoA → GPU binary (no WKB transcode)" : "WKB → Float64 transcode (CPU)"}
              style={{ background: gpuMode === val ? (val ? "#3a2e12" : "#1c2230") : "#0e1116",
                       color: gpuMode === val ? (val ? "#ffd166" : "#7fd1ff") : "#8b95a5",
                       border: "none", padding: "8px 12px", cursor: "pointer", fontWeight: gpuMode === val ? 700 : 400 }}>{lbl}</button>
          ))}
        </div>
        <select value={dsId} onChange={(e) => setDsId(e.target.value)}
          style={{ background: "#0e1116", color: "#e6e6e6", border: "1px solid #2a2f3a", borderRadius: 8, padding: "8px 10px", font: "13px ui-monospace,monospace" }}>
          {Object.entries(DATASETS).map(([id, ds]) => <option key={id} value={id}>{ds.label}</option>)}
        </select>
      </div>
      <Hud src={src} dsId={dsId} result={render?.result} viewState={viewState} err={err} busy={busy} gpuMode={gpuMode} />
    </>
  );
}

function Hud({ src, dsId, result, viewState, err, busy, gpuMode }) {
  const box = {
    position: "absolute", top: 14, left: 14, padding: "12px 14px", borderRadius: 10,
    background: "rgba(14,17,22,0.84)", color: "#e6e6e6", font: "12px/1.5 ui-monospace, monospace",
    border: "1px solid #2a2f3a", minWidth: 268, backdropFilter: "blur(4px)",
  };
  const row = (k, v, c) => (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 16 }}>
      <span style={{ color: "#8b95a5" }}>{k}</span><span style={{ color: c }}>{v}</span>
    </div>
  );
  const pct = src && result ? (result.bytesFetched / src.bytes) * 100 : 0;
  return (
    <div style={box}>
      <div style={{ fontWeight: 700, marginBottom: 6, color: "#fff" }}>
        GeoParquet-LOD · {src?.gpu ? "whole-file" : "streaming"} · <span style={{ color: result?.gpuDirect ? "#ffd166" : "#7fd1ff" }}>{result?.gpuDirect ? "⚡GPU" : "CPU"}</span> {busy && <span style={{ color: "#f0a020" }}>·{src?.gpu ? "decoding" : "streaming"}</span>}
      </div>
      {err && <div style={{ color: "#ff6b6b", whiteSpace: "pre-wrap" }}>{err}{DATASETS[dsId]?.url.startsWith("http") ? "  (big files are served by the range server — is `node range-server.mjs` running on :8787?)" : ""}</div>}
      {!src && !err && <div>opening footer of {dsId} …</div>}
      {src && (
        <>
          {row("file", `${(src.rows / 1e6).toFixed(src.rows > 1e6 ? 1 : 2)}M rows${src.bytes ? ` · ${src.bytes >= 1e9 ? (src.bytes / 1e9).toFixed(1) + " GB" : (src.bytes / 1e6).toFixed(0) + " MB"}` : ""} · 1 file`)}
          {result && <>
            {row("zoom", viewState.zoom.toFixed(1))}
            {row("scale", "1:" + Math.round(zoomToScale(viewState.zoom)).toLocaleString())}
            {row("LOD column", result.geomColumn, "#7fd1ff")}
            {result.overview && row("overview", result.overview.join(" / ") + " only", "#ffd166")}
            {row("drawn", result.count.toLocaleString())}
            {result.rowGroupsTotal != null && (
              <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid #2a2f3a" }}>
                {row("row groups in view", `${result.rowGroupsFetched}/${result.rowGroupsTotal}`, "#7fd1ff")}
                {result.pruning && row("pruned via", result.pruning === "tile_pyramid" ? "tile directory" : "footer stats", "#7fd1ff")}
                {result.requests != null && row("range requests", `${result.requests}`)}
                {row("bytes this view", `${(result.bytesFetched / 1e6).toFixed(2)} MB`, "#8ce99a")}
                {result.bytesCached > 0 && row("from cache", `${(result.bytesCached / 1e6).toFixed(2)} MB`, "#8ce99a")}
                {row("of file", pct.toFixed(pct < 1 ? 2 : 0) + "%", pct < 10 ? "#8ce99a" : "#f0a020")}
              </div>
            )}
            <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid #2a2f3a" }}>
              {result.gpuDirect ? (
                <>
                  {row("render path", "⚡ GeoArrow SoA → GPU", "#ffd166")}
                  {row("WKB transcode", "skipped", "#8ce99a")}
                </>
              ) : (
                <>
                  {row("render path", "WKB → Float64 (CPU)", "#7fd1ff")}
                  {gpuMode && row("⚡ GPU", "no SoA columns in this file", "#8b95a5")}
                </>
              )}
            </div>
          </>}
          <div style={{ marginTop: 8, color: "#8b95a5" }}>
            <span style={{ color: "#e8442c" }}>━</span> high&nbsp;
            <span style={{ color: "#f0a020" }}>━</span> medium&nbsp;
            <span style={{ color: "#78c88c" }}>━</span> local
          </div>
          <div style={{ marginTop: 6, color: "#6b7280" }}>
            ONE GeoParquet-LOD file. Open = one footer read; each view byte-range-fetches only the
            viewport's row groups + the right LOD column. The whole file is never downloaded.
          </div>
        </>
      )}
    </div>
  );
}
