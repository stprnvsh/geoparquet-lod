//! GeoParquet-LOD reader core (WASM).
//!
//! Exposes: the baked `rtree_scale` index (descend by viewport + scale), scale/zoom
//! helpers, Tier-1 visibility selection, and zero-copy WKB -> deck.gl binary transcode.
//! With the `parquet` feature, also reads GeoParquet column chunks fully in WASM.

mod rtree_scale;
mod select;
mod transcode;
#[cfg(feature = "parquet")]
mod parquet_read;
#[cfg(feature = "parquet")]
mod streaming;

use js_sys::{Float64Array, Uint32Array};
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub fn setup() {
    #[cfg(feature = "dev")]
    console_error_panic_hook::set_once();
}

// ─────────────────────────── baked rtree_scale index (§7.4.1) ───────────────────────────

#[wasm_bindgen]
pub struct GpLodIndex {
    tree: rtree_scale::ParsedTree,
}

#[wasm_bindgen]
impl GpLodIndex {
    /// Parse the rtree_scale payload (the bytes after the 16-byte GPLD blob header).
    #[wasm_bindgen(constructor)]
    pub fn new(payload: &[u8]) -> Result<GpLodIndex, JsValue> {
        rtree_scale::ParsedTree::parse(payload)
            .map(|tree| GpLodIndex { tree })
            .ok_or_else(|| JsValue::from_str("invalid rtree_scale payload"))
    }

    #[wasm_bindgen(getter)]
    pub fn num_items(&self) -> u32 {
        self.tree.num_items
    }

    #[wasm_bindgen(getter)]
    pub fn num_levels(&self) -> u32 {
        self.tree.num_levels
    }

    /// Row positions overlapping the viewport rectangle and visible at `scale`
    /// (fused space+scale pruning in one descent).
    pub fn query(&self, min_x: f64, min_y: f64, max_x: f64, max_y: f64, scale: f64) -> Uint32Array {
        Uint32Array::from(self.tree.query(min_x, min_y, max_x, max_y, scale).as_slice())
    }

    /// Convenience: same query but the scale is derived from a Web-Mercator zoom.
    pub fn query_zoom(&self, min_x: f64, min_y: f64, max_x: f64, max_y: f64, zoom: f64) -> Uint32Array {
        let s = select::zoom_to_scale(zoom);
        Uint32Array::from(self.tree.query(min_x, min_y, max_x, max_y, s).as_slice())
    }
}

// ─────────────────────────── scale / zoom helpers ───────────────────────────

#[wasm_bindgen]
pub fn zoom_to_scale(zoom: f64) -> f64 {
    select::zoom_to_scale(zoom)
}

#[wasm_bindgen]
pub fn scale_to_zoom(scale: f64) -> f64 {
    select::scale_to_zoom(scale)
}

/// Tier-1 selection without an index (range filter on the visibility columns).
#[wasm_bindgen]
pub fn tier1_select(vis_min: &[f64], vis_max: &[f64], scale: f64) -> Uint32Array {
    Uint32Array::from(select::tier1_select(vis_min, vis_max, scale).as_slice())
}

/// Tier-1 + viewport bbox filter without an index.
#[wasm_bindgen]
pub fn select_bbox_scale(
    bounds: &[f64],
    vis_min: &[f64],
    vis_max: &[f64],
    min_x: f64,
    min_y: f64,
    max_x: f64,
    max_y: f64,
    scale: f64,
) -> Uint32Array {
    Uint32Array::from(
        select::select_bbox_scale(bounds, vis_min, vis_max, min_x, min_y, max_x, max_y, scale)
            .as_slice(),
    )
}

// ─────────────────────────── WKB -> deck.gl binary transcode ───────────────────────────

/// Interleaved `[x0,y0,...]` for the selected point rows (ScatterplotLayer).
#[wasm_bindgen]
pub fn wkb_points_to_interleaved(wkb_buf: &[u8], offsets: &[u32], indices: &[u32]) -> Float64Array {
    Float64Array::from(transcode::points_to_interleaved_for(wkb_buf, offsets, indices).as_slice())
}

#[wasm_bindgen]
pub struct PathBinary {
    positions: Vec<f64>,
    starts: Vec<u32>,
}

#[wasm_bindgen]
impl PathBinary {
    #[wasm_bindgen(getter)]
    pub fn positions(&self) -> Float64Array {
        Float64Array::from(self.positions.as_slice())
    }
    #[wasm_bindgen(getter, js_name = startIndices)]
    pub fn start_indices(&self) -> Uint32Array {
        Uint32Array::from(self.starts.as_slice())
    }
    #[wasm_bindgen(getter)]
    pub fn length(&self) -> u32 {
        self.starts.len().saturating_sub(1) as u32
    }
    #[wasm_bindgen(getter, js_name = vertexCount)]
    pub fn vertex_count(&self) -> u32 {
        (self.positions.len() / 2) as u32
    }
}

/// PathLayer binary for the selected line rows.
#[wasm_bindgen]
pub fn wkb_lines_to_path(wkb_buf: &[u8], offsets: &[u32], indices: &[u32]) -> PathBinary {
    let (positions, starts) = transcode::lines_to_path_for(wkb_buf, offsets, indices);
    PathBinary { positions, starts }
}

#[wasm_bindgen]
pub struct PolygonBinary {
    positions: Vec<f64>,
    ring_starts: Vec<u32>,
    poly_starts: Vec<u32>,
}

#[wasm_bindgen]
impl PolygonBinary {
    #[wasm_bindgen(getter)]
    pub fn positions(&self) -> Float64Array {
        Float64Array::from(self.positions.as_slice())
    }
    #[wasm_bindgen(getter, js_name = primitivePolygonIndices)]
    pub fn ring_start_indices(&self) -> Uint32Array {
        Uint32Array::from(self.ring_starts.as_slice())
    }
    #[wasm_bindgen(getter, js_name = polygonIndices)]
    pub fn polygon_start_indices(&self) -> Uint32Array {
        Uint32Array::from(self.poly_starts.as_slice())
    }
    #[wasm_bindgen(getter)]
    pub fn length(&self) -> u32 {
        self.poly_starts.len().saturating_sub(1) as u32
    }
}

/// PolygonLayer binary for the selected polygon rows.
#[wasm_bindgen]
pub fn wkb_polygons_to_binary(wkb_buf: &[u8], offsets: &[u32], indices: &[u32]) -> PolygonBinary {
    let (positions, ring_starts, poly_starts) =
        transcode::polygons_to_binary_for(wkb_buf, offsets, indices);
    PolygonBinary { positions, ring_starts, poly_starts }
}

// ─────────────────────────── full-WASM parquet (feature = "parquet") ───────────────────────────

#[cfg(feature = "parquet")]
pub use parquet_read::GpLodFile;
#[cfg(feature = "parquet")]
pub use streaming::{GpLodPlan, StreamResult};
