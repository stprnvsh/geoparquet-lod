import React, { useEffect, useMemo, useState } from "react";
import DeckGL from "@deck.gl/react";
import { WebMercatorViewport } from "@deck.gl/core";
import { PathLayer, ScatterplotLayer, SolidPolygonLayer } from "@deck.gl/layers";
import { Map } from "react-map-gl/maplibre";
import "maplibre-gl/dist/maplibre-gl.css";
import { zoomToScale } from "geoparquet-lod-loader";
import { GPLODStreamSource } from "geoparquet-lod-loader/streaming";
import { makeDeckLayer } from "geoparquet-lod-loader/deckgl";

const DATA_URL = "/data.geoparquet";
const BASEMAP = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";

const HIGH = new Set([
  "highway.motorway", "highway.motorway_link", "highway.trunk", "highway.trunk_link",
  "highway.primary", "highway.primary_link",
]);
const MEDIUM = new Set(["highway.secondary", "highway.secondary_link", "highway.tertiary", "highway.tertiary_link"]);

const colorFor = (result) => (i) => {
  const v = result.attributes.type ? result.attributes.type[i] : null;
  if (HIGH.has(v)) return [232, 68, 44];
  if (MEDIUM.has(v)) return [240, 160, 32];
  return [120, 200, 140];
};
const widthFor = (result) => (i) => {
  const v = result.attributes.type ? result.attributes.type[i] : null;
  return HIGH.has(v) ? 2.4 : MEDIUM.has(v) ? 1.4 : 0.7;
};

export default function App() {
  const [source, setSource] = useState(null);
  const [error, setError] = useState(null);
  const [size, setSize] = useState({ width: window.innerWidth, height: window.innerHeight });
  const [viewState, setViewState] = useState({ longitude: 8.73, latitude: 47.5, zoom: 12, pitch: 0, bearing: 0 });
  const [render, setRender] = useState(null); // { layer, result }
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    GPLODStreamSource.fromUrl(DATA_URL).then(setSource).catch((e) => setError(String(e)));
    const onResize = () => setSize({ width: window.innerWidth, height: window.innerHeight });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => {
    if (!source) return;
    const b = source.bounds();
    if (b) setViewState((vs) => ({ ...vs, longitude: (b[0] + b[2]) / 2, latitude: (b[1] + b[3]) / 2 }));
  }, [source]);

  // Async streaming query (debounced) — fetches only the needed columns of the surviving row groups.
  useEffect(() => {
    if (!source) return;
    let cancelled = false;
    setBusy(true);
    const handle = setTimeout(async () => {
      const vp = new WebMercatorViewport({ ...viewState, width: size.width, height: size.height });
      const [minx, miny, maxx, maxy] = vp.getBounds();
      try {
        const result = await source.query({ bbox: [minx, miny, maxx, maxy], zoom: viewState.zoom, attribute: "type" });
        if (cancelled) return;
        const layer = makeDeckLayer(result, {
          PathLayer, ScatterplotLayer, SolidPolygonLayer,
          id: "gplod", color: colorFor(result), getWidth: widthFor(result),
        });
        setRender({ layer, result });
      } catch (e) {
        if (!cancelled) setError(String(e));
      } finally {
        if (!cancelled) setBusy(false);
      }
    }, 140);
    return () => { cancelled = true; clearTimeout(handle); };
  }, [source, viewState, size]);

  return (
    <>
      <DeckGL
        viewState={viewState}
        controller
        onViewStateChange={(e) => setViewState(e.viewState)}
        layers={render?.layer ? [render.layer] : []}
        style={{ position: "absolute", inset: 0 }}
      >
        <Map mapStyle={BASEMAP} />
      </DeckGL>
      <Hud source={source} result={render?.result} viewState={viewState} error={error} busy={busy} />
    </>
  );
}

function Hud({ source, result, viewState, error, busy }) {
  const box = {
    position: "absolute", top: 14, left: 14, padding: "12px 14px", borderRadius: 10,
    background: "rgba(14,17,22,0.82)", color: "#e6e6e6", font: "12px/1.5 ui-monospace, monospace",
    border: "1px solid #2a2f3a", minWidth: 250, backdropFilter: "blur(4px)",
  };
  const row = (k, v, c) => (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 16 }}>
      <span style={{ color: "#8b95a5" }}>{k}</span><span style={{ color: c }}>{v}</span>
    </div>
  );
  const pct = source && result ? Math.round((result.bytesFetched / source.size) * 100) : 0;
  return (
    <div style={box}>
      <div style={{ fontWeight: 700, marginBottom: 6, color: "#fff" }}>
        GeoParquet-LOD · streaming WASM reader {busy && <span style={{ color: "#f0a020" }}>·fetching</span>}
      </div>
      {error && <div style={{ color: "#ff6b6b", whiteSpace: "pre-wrap" }}>{error}</div>}
      {!source && !error && <div>opening data.geoparquet (footer only) …</div>}
      {source && result && (
        <>
          {row("file", `${source.numRows.toLocaleString()} rows · ${(source.size / 1e6).toFixed(1)} MB`)}
          {row("zoom", viewState.zoom.toFixed(1))}
          {row("scale", "1:" + Math.round(zoomToScale(viewState.zoom)).toLocaleString())}
          {row("LOD column", result.geomColumn, "#7fd1ff")}
          {row("drawn", result.count.toLocaleString())}
          <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid #2a2f3a" }}>
            {row("row groups in view", `${result.rowGroupsFetched}/${result.rowGroupsTotal}`, "#7fd1ff")}
            {row("columns fetched", `${result.columnsFetched.length} (geom+bbox+vis+attr)`)}
            {row("range requests", result.requests)}
            {row("bytes this view", `${(result.bytesFetched / 1e6).toFixed(2)} MB`, "#8ce99a")}
            {row("of full file", pct + "%", pct < 40 ? "#8ce99a" : "#f0a020")}
          </div>
          <div style={{ marginTop: 8, color: "#8b95a5" }}>
            <span style={{ color: "#e8442c" }}>━</span> high&nbsp;
            <span style={{ color: "#f0a020" }}>━</span> medium&nbsp;
            <span style={{ color: "#78c88c" }}>━</span> local
          </div>
          <div style={{ marginTop: 6, color: "#6b7280" }}>
            spatial: only row groups whose bbox meets the viewport are fetched (zoom into a corner → fewer). columnar: only the chosen LOD column + bbox + visibility. never the whole file.
          </div>
        </>
      )}
    </div>
  );
}
