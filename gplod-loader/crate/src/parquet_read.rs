//! Full-WASM GeoParquet read (arrow2 + parquet2, pure-Rust snappy/gzip codecs).
//!
//! Reads `geo`/`geo_lod` file metadata, decodes selected column chunks (column projection),
//! and extracts the footer-external `rtree_scale` blob — all inside WASM linear memory.

use std::io::Cursor;

use arrow2::array::{Array, BinaryArray, PrimitiveArray, StructArray, Utf8Array};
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
