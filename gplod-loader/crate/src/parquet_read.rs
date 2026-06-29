//! Full-WASM GeoParquet read (arrow2 + parquet2, pure-Rust snappy/gzip codecs).
//!
//! Reads `geo`/`geo_lod` file metadata, decodes selected column chunks (column projection),
//! and extracts the footer-external `rtree_scale` blob — all inside WASM linear memory.

use std::io::Cursor;

use arrow2::array::{Array, BinaryArray, ListArray, PrimitiveArray, StructArray, Utf8Array};
use arrow2::io::parquet::read;
use js_sys::{Float64Array, Uint32Array, Uint8Array};
use serde_json::Value;
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct GpLodFile {
    bytes: Vec<u8>,
    geo_lod_json: String,
    geo_json: String,
    num_rows: u32,
}

fn err(e: impl std::fmt::Display) -> JsValue {
    JsValue::from_str(&e.to_string())
}

#[wasm_bindgen]
impl GpLodFile {
    /// Parse the Parquet footer + `geo`/`geo_lod` metadata (no column decode yet).
    #[wasm_bindgen(constructor)]
    pub fn new(bytes: &[u8]) -> Result<GpLodFile, JsValue> {
        let mut reader = Cursor::new(bytes);
        let metadata = read::read_metadata(&mut reader).map_err(err)?;
        let num_rows = metadata.num_rows as u32;
        let mut geo = String::new();
        let mut geo_lod = String::new();
        if let Some(kv) = metadata.key_value_metadata.as_ref() {
            for entry in kv {
                if let Some(v) = entry.value.as_ref() {
                    match entry.key.as_str() {
                        "geo" => geo = v.clone(),
                        "geo_lod" => geo_lod = v.clone(),
                        _ => {}
                    }
                }
            }
        }
        if geo_lod.is_empty() {
            return Err(JsValue::from_str("not a GP-LOD file (no geo_lod metadata key)"));
        }
        Ok(GpLodFile { bytes: bytes.to_vec(), geo_lod_json: geo_lod, geo_json: geo, num_rows })
    }

    #[wasm_bindgen(getter, js_name = geoLod)]
    pub fn geo_lod(&self) -> String {
        self.geo_lod_json.clone()
    }

    #[wasm_bindgen(getter)]
    pub fn geo(&self) -> String {
        self.geo_json.clone()
    }

    #[wasm_bindgen(getter, js_name = numRows)]
    pub fn num_rows(&self) -> u32 {
        self.num_rows
    }

    fn column_arrays(&self, name: &str) -> Result<Vec<Box<dyn Array>>, JsValue> {
        let mut reader = Cursor::new(&self.bytes[..]);
        let metadata = read::read_metadata(&mut reader).map_err(err)?;
        let schema = read::infer_schema(&metadata).map_err(err)?;
        let proj = schema.filter(|_, f| f.name == name);
        if proj.fields.is_empty() {
            return Err(JsValue::from_str(&format!("column not found: {name}")));
        }
        let fr = read::FileReader::new(
            Cursor::new(&self.bytes[..]),
            metadata.row_groups,
            proj,
            None,
            None,
            None,
        );
        let mut out = Vec::new();
        for chunk in fr {
            let chunk = chunk.map_err(err)?;
            out.push(chunk.into_arrays().remove(0));
        }
        Ok(out)
    }

    /// Read a Float64 column (e.g. `vis_min_scale`) across all row groups.
    #[wasm_bindgen(js_name = readF64)]
    pub fn read_f64(&self, name: &str) -> Result<Float64Array, JsValue> {
        let arrays = self.column_arrays(name)?;
        let mut out: Vec<f64> = Vec::with_capacity(self.num_rows as usize);
        for a in &arrays {
            let p = a
                .as_any()
                .downcast_ref::<PrimitiveArray<f64>>()
                .ok_or_else(|| JsValue::from_str(&format!("{name} is not Float64")))?;
            out.extend_from_slice(p.values());
        }
        Ok(Float64Array::from(out.as_slice()))
    }

    /// Read a GeoArrow struct-of-arrays (SoA) geometry column directly into GPU-ready binary —
    /// interleaved [x0,y0,x1,y1,…] positions + per-feature `startIndices` (and ring/poly starts
    /// for polygons), with NO WKB parse.  The list offsets ARE the deck.gl startIndices.
    /// Geometry kind: 1=point, 2=polygon, 3=line.
    #[wasm_bindgen(js_name = readSoa)]
    pub fn read_soa(&self, name: &str) -> Result<SoaColumn, JsValue> {
        let arrays = self.column_arrays(name)?;
        let mut pos: Vec<f64> = Vec::new();
        let mut starts: Vec<u32> = vec![0];
        let mut ring_starts: Vec<u32> = vec![0];
        let mut poly_starts: Vec<u32> = vec![0];
        let mut kind: u8 = 3;
        for a in &arrays {
            if let Some(la) = a.as_any().downcast_ref::<ListArray<i32>>() {
                let vals = la.values();
                if let Some(st) = vals.as_any().downcast_ref::<StructArray>() {
                    kind = 3; // line: List<Struct<x,y>>
                    let (xf, yf) = soa_xy(st)?;
                    let o = la.offsets().buffer().as_slice();
                    for r in 0..la.len() {
                        for v in (o[r] as usize)..(o[r + 1] as usize) { pos.push(xf.value(v)); pos.push(yf.value(v)); }
                        starts.push((pos.len() / 2) as u32);
                    }
                } else if let Some(inner) = vals.as_any().downcast_ref::<ListArray<i32>>() {
                    kind = 2; // polygon: List<List<Struct<x,y>>>
                    let st = inner.values().as_any().downcast_ref::<StructArray>()
                        .ok_or_else(|| err("SoA polygon inner is not Struct<x,y>"))?;
                    let (xf, yf) = soa_xy(st)?;
                    let ro = inner.offsets().buffer().as_slice();  // ring -> vertices
                    let po = la.offsets().buffer().as_slice();     // feature -> rings
                    for r in 0..la.len() {
                        for ring in (po[r] as usize)..(po[r + 1] as usize) {
                            for v in (ro[ring] as usize)..(ro[ring + 1] as usize) { pos.push(xf.value(v)); pos.push(yf.value(v)); }
                            ring_starts.push((pos.len() / 2) as u32);
                        }
                        poly_starts.push((ring_starts.len() - 1) as u32);
                    }
                } else {
                    return Err(err("SoA column nesting unsupported (expected List<Struct> or List<List<Struct>>)"));
                }
            } else if let Some(st) = a.as_any().downcast_ref::<StructArray>() {
                kind = 1; // point: Struct<x,y>
                let (xf, yf) = soa_xy(st)?;
                for i in 0..st.len() { pos.push(xf.value(i)); pos.push(yf.value(i)); starts.push((pos.len() / 2) as u32); }
            } else {
                return Err(err("not a GeoArrow SoA column (expected a List/Struct geometry)"));
            }
        }
        Ok(SoaColumn {
            positions: Float64Array::from(pos.as_slice()),
            start_indices: Uint32Array::from(starts.as_slice()),
            ring_starts: Uint32Array::from(ring_starts.as_slice()),
            poly_starts: Uint32Array::from(poly_starts.as_slice()),
            kind,
        })
    }

    /// Read a binary (WKB) column as packed bytes + u32 offsets (n+1).
    #[wasm_bindgen(js_name = readWkb)]
    pub fn read_wkb(&self, name: &str) -> Result<WkbColumn, JsValue> {
        let arrays = self.column_arrays(name)?;
        let mut buffer: Vec<u8> = Vec::new();
        let mut offsets: Vec<u32> = Vec::with_capacity(self.num_rows as usize + 1);
        offsets.push(0);
        for a in &arrays {
            let b = a
                .as_any()
                .downcast_ref::<BinaryArray<i32>>()
                .ok_or_else(|| JsValue::from_str(&format!("{name} is not Binary")))?;
            for i in 0..b.len() {
                buffer.extend_from_slice(b.value(i));
                offsets.push(buffer.len() as u32);
            }
        }
        Ok(WkbColumn {
            buffer: Uint8Array::from(buffer.as_slice()),
            offsets: Uint32Array::from(offsets.as_slice()),
        })
    }

    /// Read a UTF-8 string column as packed bytes + u32 offsets (n+1); JS slices to strings.
    #[wasm_bindgen(js_name = readUtf8)]
    pub fn read_utf8(&self, name: &str) -> Result<WkbColumn, JsValue> {
        let arrays = self.column_arrays(name)?;
        let mut buffer: Vec<u8> = Vec::new();
        let mut offsets: Vec<u32> = Vec::with_capacity(self.num_rows as usize + 1);
        offsets.push(0);
        for a in &arrays {
            let s = a
                .as_any()
                .downcast_ref::<Utf8Array<i32>>()
                .ok_or_else(|| JsValue::from_str(&format!("{name} is not Utf8")))?;
            for i in 0..s.len() {
                buffer.extend_from_slice(s.value(i).as_bytes());
                offsets.push(buffer.len() as u32);
            }
        }
        Ok(WkbColumn {
            buffer: Uint8Array::from(buffer.as_slice()),
            offsets: Uint32Array::from(offsets.as_slice()),
        })
    }

    /// Read the bbox covering struct column as flat `[minx,miny,maxx,maxy, ...]`.
    #[wasm_bindgen(js_name = readBbox)]
    pub fn read_bbox(&self, bbox_col: &str) -> Result<Float64Array, JsValue> {
        let arrays = self.column_arrays(bbox_col)?;
        let mut out: Vec<f64> = Vec::with_capacity(self.num_rows as usize * 4);
        for a in &arrays {
            let st = a
                .as_any()
                .downcast_ref::<StructArray>()
                .ok_or_else(|| JsValue::from_str("bbox column is not a struct"))?;
            let fields = st.values();
            let names: Vec<&str> = match st.data_type() {
                arrow2::datatypes::DataType::Struct(fs) => fs.iter().map(|f| f.name.as_str()).collect(),
                _ => return Err(JsValue::from_str("bad bbox struct type")),
            };
            let col = |want: &str| -> Option<&PrimitiveArray<f64>> {
                names.iter().position(|n| *n == want).and_then(|i| {
                    fields[i].as_any().downcast_ref::<PrimitiveArray<f64>>()
                })
            };
            let (xmin, ymin, xmax, ymax) = (
                col("xmin").ok_or_else(|| JsValue::from_str("no xmin"))?,
                col("ymin").ok_or_else(|| JsValue::from_str("no ymin"))?,
                col("xmax").ok_or_else(|| JsValue::from_str("no xmax"))?,
                col("ymax").ok_or_else(|| JsValue::from_str("no ymax"))?,
            );
            for i in 0..st.len() {
                out.push(xmin.value(i));
                out.push(ymin.value(i));
                out.push(xmax.value(i));
                out.push(ymax.value(i));
            }
        }
        Ok(Float64Array::from(out.as_slice()))
    }

    /// Extract the `rtree_scale` payload from the footer-external blob (§7.2), if present.
    #[wasm_bindgen(js_name = rtreeScalePayload)]
    pub fn rtree_scale_payload(&self) -> Result<Option<Uint8Array>, JsValue> {
        let glod: Value = serde_json::from_str(&self.geo_lod_json).map_err(err)?;
        let indexes = glod.get("indexes").and_then(|v| v.as_array());
        let desc = match indexes {
            Some(arr) => arr.iter().find(|d| d.get("kind").and_then(|k| k.as_str()) == Some("rtree_scale")),
            None => None,
        };
        let Some(desc) = desc else { return Ok(None) };
        let footer_offset = desc.get("footer_offset").and_then(|v| v.as_u64()).ok_or_else(|| err("no footer_offset"))?;
        let length = desc.get("length").and_then(|v| v.as_u64()).ok_or_else(|| err("no length"))?;
        match extract_blob_payload(&self.bytes, footer_offset, length) {
            Some(p) => Ok(Some(Uint8Array::from(p.as_slice()))),
            None => Ok(None),
        }
    }
}

#[wasm_bindgen]
pub struct WkbColumn {
    buffer: Uint8Array,
    offsets: Uint32Array,
}

#[wasm_bindgen]
impl WkbColumn {
    #[wasm_bindgen(getter)]
    pub fn buffer(&self) -> Uint8Array {
        self.buffer.clone()
    }
    #[wasm_bindgen(getter)]
    pub fn offsets(&self) -> Uint32Array {
        self.offsets.clone()
    }
}

/// GPU-ready geometry decoded from a GeoArrow SoA column (M2 reader): interleaved positions and
/// the offset buffers deck.gl/kepler ingest directly — no WKB parse.
#[wasm_bindgen]
pub struct SoaColumn {
    positions: Float64Array,
    start_indices: Uint32Array,
    ring_starts: Uint32Array,
    poly_starts: Uint32Array,
    kind: u8,
}

#[wasm_bindgen]
impl SoaColumn {
    #[wasm_bindgen(getter)]
    pub fn positions(&self) -> Float64Array { self.positions.clone() }
    #[wasm_bindgen(getter, js_name = startIndices)]
    pub fn start_indices(&self) -> Uint32Array { self.start_indices.clone() }
    #[wasm_bindgen(getter, js_name = ringStarts)]
    pub fn ring_starts(&self) -> Uint32Array { self.ring_starts.clone() }
    #[wasm_bindgen(getter, js_name = polyStarts)]
    pub fn poly_starts(&self) -> Uint32Array { self.poly_starts.clone() }
    #[wasm_bindgen(getter)]
    pub fn kind(&self) -> u8 { self.kind }
}

/// Find the x / y child arrays of a GeoArrow separated `Struct<x,y[,z]>` coordinate array.
fn soa_xy<'a>(st: &'a StructArray) -> Result<(&'a PrimitiveArray<f64>, &'a PrimitiveArray<f64>), JsValue> {
    let fields = st.values();
    let names: Vec<&str> = match st.data_type() {
        arrow2::datatypes::DataType::Struct(fs) => fs.iter().map(|f| f.name.as_str()).collect(),
        _ => return Err(err("SoA coord is not a struct")),
    };
    let col = |w: &str| names.iter().position(|n| *n == w)
        .and_then(|i| fields[i].as_any().downcast_ref::<PrimitiveArray<f64>>());
    Ok((col("x").ok_or_else(|| err("SoA struct missing x"))?,
        col("y").ok_or_else(|| err("SoA struct missing y"))?))
}

/// Offset-from-footer blob extraction (§7.2) + strip the 16-byte GPLD header (§7.3).
fn extract_blob_payload(bytes: &[u8], footer_offset: u64, length: u64) -> Option<Vec<u8>> {
    if bytes.len() < 8 || &bytes[bytes.len() - 4..] != b"PAR1" {
        return None;
    }
    let footer_len =
        i32::from_le_bytes(bytes[bytes.len() - 8..bytes.len() - 4].try_into().ok()?) as usize;
    let footer_start = bytes.len().checked_sub(8 + footer_len)?;
    let blob_start = footer_start.checked_sub(footer_offset as usize)?;
    let blob = bytes.get(blob_start..blob_start + length as usize)?;
    if blob.len() < 16 || &blob[0..4] != b"GPLD" {
        return None;
    }
    let payload_len = u64::from_le_bytes(blob[8..16].try_into().ok()?) as usize;
    blob.get(16..16 + payload_len).map(|p| p.to_vec())
}
