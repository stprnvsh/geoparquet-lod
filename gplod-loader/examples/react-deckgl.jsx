// Minimal React + deck.gl demo of a GeoParquet-LOD source with zoom-driven LOD.
// Drop into a Vite React app:  npm i geoparquet-lod-loader @deck.gl/react @deck.gl/layers maplibre-gl react-map-gl
import React, { useEffect, useMemo, useState } from "react";
import DeckGL from "@deck.gl/react";
import { PathLayer, ScatterplotLayer, SolidPolygonLayer } from "@deck.gl/layers";
import { Map } from "react-map-gl/maplibre";
import "maplibre-gl/dist/maplibre-gl.css";
import { GPLODSource } from "geoparquet-lod-loader";
import { makeDeckLayer } from "geoparquet-lod-loader/deckgl";

const FILE_URL = "/winterthur_lod.geoparquet"; // served from /public
const PALETTE = {
  "highway.motorway": [232, 68, 44], "highway.motorway_link": [232, 68, 44],
  "highway.trunk": [232, 68, 44], "highway.primary": [232, 68, 44], "highway.primary_link": [232, 68, 44],
  "highway.secondary": [240, 160, 32], "highway.tertiary": [240, 160, 32],
};
const colorFor = (result) => (i) => PALETTE[result.attributes.type[i]] || [127, 191, 127];

// Convert a deck viewState into a viewport bbox (with a little prefetch margin).
function viewBbox({ longitude, latitude, zoom }) {
  const span = 360 / 2 ** zoom; // rough degrees across at this zoom
  const w = span * 0.7, h = span * 0.45;
  return [longitude - w, latitude - h, longitude + w, latitude + h];
}

export default function App() {
  const [source, setSource] = useState(null);
  const [viewState, setViewState] = useState({ longitude: 8.73, latitude: 47.5, zoom: 12 });

  useEffect(() => {
    GPLODSource.fromUrl(FILE_URL).then(setSource);
  }, []);

  const layer = useMemo(() => {
    if (!source) return null;
    const result = source.query({
      bbox: viewBbox(viewState),
      zoom: viewState.zoom,
      attributes: ["type"],
    });
    return makeDeckLayer(result, {
      PathLayer, ScatterplotLayer, SolidPolygonLayer,
      id: "roads",
      width: 1.6,
      color: colorFor(result),
    });
  }, [source, viewState]);

  return (
    <DeckGL
      viewState={viewState}
      controller
      onViewStateChange={(e) => setViewState(e.viewState)}
      layers={layer ? [layer] : []}
      style={{ position: "absolute", inset: 0 }}
    >
      <Map mapStyle="https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json" />
    </DeckGL>
  );
}
