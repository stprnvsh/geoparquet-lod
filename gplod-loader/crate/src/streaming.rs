//! Byte-range row-group streaming (cloud-native, in-WASM).
//!
//! `GpLodPlan` parses the footer from a tail fetch and exposes per-row-group bbox + scale
//! statistics and byte ranges, so JS can prune row groups by viewport + scale and fetch only
//! the surviving spans.  `stream_query` then decodes just those row groups (via a sparse
//! reader over the fetched bytes), applies the per-row viewport + Tier-1 filter, and returns
//! GPU-ready binary — all without ever holding the whole file.

use std::io::{self, Cursor, Read, Seek, SeekFrom};

use arrow2::array::{Array, BinaryArray, ListArray, PrimitiveArray, StructArray, Utf8Array};
use arrow2::datatypes::Schema;
use arrow2::io::parquet::read::{self, FileMetaData};
use js_sys::{Float64Array, Uint32Array, Uint8Array};
use parquet2::metadata::{ColumnChunkMetaData, RowGroupMetaData};
use parquet2::statistics::PrimitiveStatistics;
use serde_json::Value;
use wasm_bindgen::prelude::*;

use crate::transcode;

fn err(e: impl std::fmt::Display) -> JsValue {
    JsValue::from_str(&e.to_string())
}

// ── a Read+Seek over a set of fetched byte segments (no whole-file allocation) ──
struct SparseReader {
    segs: Vec<(u64, Vec<u8>)>, // (file offset, bytes), sorted by offset
    len: u64,
    pos: u64,
}
impl Read for SparseReader {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        for (off, data) in &self.segs {
            let end = off + data.len() as u64;
            if self.pos >= *off && self.pos < end {
                let local = (self.pos - off) as usize;
                let n = buf.len().min(data.len() - local);
                buf[..n].copy_from_slice(&data[local..local + n]);
                self.pos += n as u64;
                return Ok(n);
            }
        }
        Ok(0) // gap / EOF -> arrow2 surfaces this as a clear page-size error, never a hang
    }
}
impl Seek for SparseReader {
    fn seek(&mut self, p: SeekFrom) -> io::Result<u64> {
        let target: i64 = match p {
            SeekFrom::Start(n) => n as i64,
            SeekFrom::End(n) => self.len as i64 + n,
            SeekFrom::Current(n) => self.pos as i64 + n,
        };
        if target < 0 {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "negative seek"));
        }
        self.pos = target as u64;
        Ok(self.pos)
    }
}

fn stat_min(col: &ColumnChunkMetaData) -> Option<f64> {
    let p = col.statistics()?.ok()?;
    p.as_any().downcast_ref::<PrimitiveStatistics<f64>>()?.min_value
}
fn stat_max(col: &ColumnChunkMetaData) -> Option<f64> {
    let p = col.statistics()?.ok()?;
    p.as_any().downcast_ref::<PrimitiveStatistics<f64>>()?.max_value
}
fn find_col<'a>(rg: &'a RowGroupMetaData, path: &[&str]) -> Option<&'a ColumnChunkMetaData> {
    rg.columns().iter().find(|c| {
        let p = &c.descriptor().path_in_schema;
        p.len() == path.len() && p.iter().zip(path).all(|(a, b)| a == b)
    })
}

#[wasm_bindgen]
pub struct GpLodPlan {
    metadata: FileMetaData,
    schema: Schema,
    geo_lod_json: String,
    geo_json: String,
    file_len: u64,
    footer_len: u64,
    bbox_column: String,
    vis_min_col: String,
    vis_max_col: String,
}

#[wasm_bindgen]
impl GpLodPlan {
    /// Parse the footer from a tail fetch (must contain the whole footer).  `file_len`
    /// is the true file size (from the suffix range's Content-Range header).
    #[wasm_bindgen(constructor)]
    pub fn new(tail: &[u8], file_len: f64) -> Result<GpLodPlan, JsValue> {
        let n = tail.len();
        if n < 8 || &tail[n - 4..] != b"PAR1" {
            return Err(JsValue::from_str("tail does not end with the Parquet magic 'PAR1'"));
        }
        let footer_len = i32::from_le_bytes(tail[n - 8..n - 4].try_into().map_err(err)?) as u64;
        if footer_len as usize + 8 > n {
            return Err(JsValue::from_str("tail is shorter than the Parquet footer; fetch a larger tail"));
        }
        let mut reader = Cursor::new(tail);
        let metadata = read::read_metadata(&mut reader).map_err(err)?;
        let schema = read::infer_schema(&metadata).map_err(err)?;

        let mut geo_lod = String::new();
        let mut geo = String::new();
        if let Some(kv) = metadata.key_value_metadata.as_ref() {
            for e in kv {
                if let Some(v) = e.value.as_ref() {
                    match e.key.as_str() {
                        "geo_lod" => geo_lod = v.clone(),
                        "geo" => geo = v.clone(),
                        _ => {}
                    }
                }
            }
        }
        if geo_lod.is_empty() {
            return Err(JsValue::from_str("not a GP-LOD file (no geo_lod)"));
        }
        let bbox_column = bbox_col_from_geo(&geo).unwrap_or_else(|| "bbox".to_string());
        let (vis_min_col, vis_max_col) = vis_cols_from_geo_lod(&geo_lod);
        Ok(GpLodPlan {
            metadata, schema, geo_lod_json: geo_lod, geo_json: geo,
            file_len: file_len as u64, footer_len, bbox_column, vis_min_col, vis_max_col,
        })
    }

    #[wasm_bindgen(getter, js_name = geoLod)]
    pub fn geo_lod(&self) -> String { self.geo_lod_json.clone() }
    #[wasm_bindgen(getter)]
    pub fn geo(&self) -> String { self.geo_json.clone() }
    #[wasm_bindgen(getter, js_name = numRowGroups)]
    pub fn num_row_groups(&self) -> u32 { self.metadata.row_groups.len() as u32 }
    #[wasm_bindgen(getter, js_name = numRows)]
    pub fn num_rows(&self) -> u32 { self.metadata.num_rows as u32 }

    /// [minx, miny, maxx, maxy] for row group `i` from the bbox covering child stats (or empty).
    #[wasm_bindgen(js_name = rowGroupBbox)]
    pub fn row_group_bbox(&self, i: u32) -> Float64Array {
        let rg = &self.metadata.row_groups[i as usize];
        let bc = self.bbox_column.as_str();
        let g = |leaf: &str, max: bool| find_col(rg, &[bc, leaf]).and_then(|c| if max { stat_max(c) } else { stat_min(c) });
        match (g("xmin", false), g("ymin", false), g("xmax", true), g("ymax", true)) {
            (Some(a), Some(b), Some(c), Some(d)) => Float64Array::from([a, b, c, d].as_slice()),
            _ => Float64Array::new_with_length(0),
        }
    }

    /// [min_vis_min, max_vis_max] scale span for row group `i` (or empty).
    #[wasm_bindgen(js_name = rowGroupScale)]
    pub fn row_group_scale(&self, i: u32) -> Float64Array {
        let rg = &self.metadata.row_groups[i as usize];
        let vmin = find_col(rg, &[self.vis_min_col.as_str()]).and_then(stat_min);
        let vmax = find_col(rg, &[self.vis_max_col.as_str()]).and_then(stat_max);
        match (vmin, vmax) {
            (Some(a), Some(b)) => Float64Array::from([a, b].as_slice()),
            _ => Float64Array::new_with_length(0),
        }
    }

    #[wasm_bindgen(getter, js_name = bboxColumn)]
    pub fn bbox_column_name(&self) -> String { self.bbox_column.clone() }
    #[wasm_bindgen(getter, js_name = visMinColumn)]
    pub fn vis_min_column(&self) -> String { self.vis_min_col.clone() }
    #[wasm_bindgen(getter, js_name = visMaxColumn)]
    pub fn vis_max_column(&self) -> String { self.vis_max_col.clone() }

    /// Byte ranges [start, len, start, len, ...] of the leaf column chunks in row group `i`
    /// whose top-level name is in `names` (a struct like `bbox` contributes all 4 leaf chunks).
    /// This is the per-column projection: fetch only these bytes, not the whole row group.
    #[wasm_bindgen(js_name = columnRanges)]
    pub fn column_ranges(&self, i: u32, names: Vec<String>) -> Float64Array {
        let rg = &self.metadata.row_groups[i as usize];
        let mut out: Vec<f64> = Vec::new();
        for c in rg.columns() {
            let top = c.descriptor().path_in_schema.first().map(|s| s.as_str()).unwrap_or("");
            if names.iter().any(|n| n == top) {
                let (s, l) = c.byte_range();
                out.push(s as f64);
                out.push(l as f64);
            }
        }
        Float64Array::from(out.as_slice())
    }

    /// Byte span [start, end) covering all column chunks of row group `i` (for one range GET).
    #[wasm_bindgen(js_name = rowGroupByteRange)]
    pub fn row_group_byte_range(&self, i: u32) -> Float64Array {
        let rg = &self.metadata.row_groups[i as usize];
        let mut start = u64::MAX;
        let mut end = 0u64;
        for c in rg.columns() {
            let (s, l) = c.byte_range();
            start = start.min(s);
            end = end.max(s + l);
        }
        Float64Array::from([start as f64, end as f64].as_slice())
    }

    /// [start, length] of the embedded rtree_scale blob (footer-external), or empty.
    #[wasm_bindgen(js_name = rtreeScaleRange)]
    pub fn rtree_scale_range(&self) -> Float64Array {
        let glod: Value = match serde_json::from_str(&self.geo_lod_json) {
            Ok(v) => v,
            Err(_) => return Float64Array::new_with_length(0),
        };
        let desc = glod.get("indexes").and_then(|a| a.as_array()).and_then(|a| {
            a.iter().find(|d| d.get("kind").and_then(|k| k.as_str()) == Some("rtree_scale"))
        });
        if let Some(d) = desc {
            let fo = d.get("footer_offset").and_then(|v| v.as_u64());
            let len = d.get("length").and_then(|v| v.as_u64());
            if let (Some(fo), Some(len)) = (fo, len) {
                let footer_start = self.file_len - 8 - self.footer_len;
                let blob_start = footer_start - fo;
                return Float64Array::from([blob_start as f64, len as f64].as_slice());
            }
        }
        Float64Array::new_with_length(0)
    }

    /// Decode the surviving row groups (sparse) and select rows by viewport + scale.
    #[wasm_bindgen(js_name = streamQuery)]
    pub fn stream_query(
        &self,
        seg_offsets: &[f64],
        seg_lens: &[u32],
        seg_bytes: &[u8],
        rg_indices: &[u32],
        geom_column: &str,
        attribute: Option<String>,
        min_x: f64, min_y: f64, max_x: f64, max_y: f64,
        scale: f64,
    ) -> Result<StreamResult, JsValue> {
        // Empty selection of row groups -> empty result (no decode).
        if rg_indices.is_empty() {
            return Ok(StreamResult::empty());
        }
        // Build the sparse reader from the fetched segments.
        let mut segs = Vec::with_capacity(seg_offsets.len());
        let mut pos = 0usize;
        for k in 0..seg_offsets.len() {
            let l = seg_lens[k] as usize;
            segs.push((seg_offsets[k] as u64, seg_bytes[pos..pos + l].to_vec()));
            pos += l;
        }
        segs.sort_by_key(|s| s.0);
        let reader = SparseReader { segs, len: self.file_len, pos: 0 };

        let bc = self.bbox_column.clone();
        let (vmin_name, vmax_name) = (self.vis_min_col.clone(), self.vis_max_col.clone());
        let attr = attribute.clone();
        let mut needed: Vec<String> = vec![geom_column.into(), bc.clone(), vmin_name.clone(), vmax_name.clone()];
        if let Some(a) = &attr { needed.push(a.clone()); }
        let proj = self.schema.clone().filter(|_, f| needed.iter().any(|n| n == &f.name));

        let names: Vec<&str> = proj.fields.iter().map(|f| f.name.as_str()).collect();
        let idx_of = |name: &str| names.iter().position(|n| *n == name);
        let gi = idx_of(geom_column).ok_or_else(|| err(format!("geometry column '{geom_column}' not in file")))?;
        let bi = idx_of(&bc).ok_or_else(|| err(format!("bbox covering column '{bc}' not in file (required for streaming)")))?;
        let vmini = idx_of(&vmin_name).ok_or_else(|| err(format!("visibility column '{vmin_name}' not in file")))?;
        let vmaxi = idx_of(&vmax_name).ok_or_else(|| err(format!("visibility column '{vmax_name}' not in file")))?;
        let ai = attr.as_ref().and_then(|a| idx_of(a));

        let rgs: Vec<RowGroupMetaData> =
            rg_indices.iter().map(|&i| self.metadata.row_groups[i as usize].clone()).collect();
        let fr = read::FileReader::new(reader, rgs, proj.clone(), None, None, None);

        let mut wkb: Vec<u8> = Vec::new();
        let mut offs: Vec<u32> = vec![0];
        // GeoArrow struct-of-arrays accumulators (M2 streaming): if the geom column is List<Struct>
        // (line) or Struct (point) we decode straight to coords — no WKB parse.
        let mut soa_coords: Vec<f64> = Vec::new();
        let mut soa_offs: Vec<u32> = vec![0];
        let mut is_soa = false;
        let mut soa_point = false;
        let mut bounds: Vec<f64> = Vec::new();
        let mut vmin: Vec<f64> = Vec::new();
        let mut vmax: Vec<f64> = Vec::new();
        let mut attr_utf8_buf: Vec<u8> = Vec::new();
        let mut attr_utf8_offs: Vec<u32> = vec![0];
        let mut attr_num: Vec<f64> = Vec::new();
        let mut attr_kind: u8 = 0; // 0 none, 1 utf8, 2 f64

        for chunk in fr {
            let chunk = chunk.map_err(err)?;
            let arrays = chunk.arrays();
            let garr = arrays[gi].as_ref();
            if let Some(la) = garr.as_any().downcast_ref::<ListArray<i32>>() {
                is_soa = true; // line SoA: List<Struct<x,y>>
                let st = la.values().as_any().downcast_ref::<StructArray>().ok_or_else(|| err("SoA values not Struct"))?;
                let (xf, yf) = soa_xy(st)?;
                let o = la.offsets().buffer().as_slice();
                for r in 0..la.len() {
                    for v in (o[r] as usize)..(o[r + 1] as usize) { soa_coords.push(xf.value(v)); soa_coords.push(yf.value(v)); }
                    soa_offs.push((soa_coords.len() / 2) as u32);
                }
            } else if let Some(st) = garr.as_any().downcast_ref::<StructArray>() {
                is_soa = true; soa_point = true; // point SoA: Struct<x,y>
                let (xf, yf) = soa_xy(st)?;
                for r in 0..st.len() { soa_coords.push(xf.value(r)); soa_coords.push(yf.value(r)); soa_offs.push((soa_coords.len() / 2) as u32); }
            } else {
                let b = garr.as_any().downcast_ref::<BinaryArray<i32>>().ok_or_else(|| err("geometry column is not Binary/WKB or a line/point SoA"))?;
                for r in 0..b.len() { wkb.extend_from_slice(b.value(r)); offs.push(wkb.len() as u32); }
            }
            let st = arrays[bi].as_any().downcast_ref::<StructArray>().ok_or_else(|| err("bbox column is not a struct"))?;
            push_bbox(st, &mut bounds)?;
            extend_f64(arrays[vmini].as_ref(), &mut vmin)?;
            extend_f64(arrays[vmaxi].as_ref(), &mut vmax)?;
            if let Some(i) = ai {
                let a = arrays[i].as_ref();
                if let Some(s) = a.as_any().downcast_ref::<Utf8Array<i32>>() {
                    attr_kind = 1;
                    for r in 0..s.len() { attr_utf8_buf.extend_from_slice(s.value(r).as_bytes()); attr_utf8_offs.push(attr_utf8_buf.len() as u32); }
                } else if let Some(p) = a.as_any().downcast_ref::<PrimitiveArray<f64>>() {
                    attr_kind = 2;
                    attr_num.extend_from_slice(p.values());
                } else {
                    return Err(err("attribute column type unsupported (only utf8 / float64 in streaming v1)"));
                }
            }
        }

        // Per-row viewport + Tier-1 filter (length-reconciled, matching select.rs).
        let n = vmin.len().min(vmax.len()).min(bounds.len() / 4);
        let mut selected: Vec<u32> = Vec::new();
        for r in 0..n {
            let b = &bounds[r * 4..r * 4 + 4];
            let overlap = !(b[2] < min_x || b[0] > max_x || b[3] < min_y || b[1] > max_y);
            if overlap && vmin[r] <= scale && scale < vmax[r] {
                selected.push(r as u32);
            }
        }

        let mut result = StreamResult::empty();
        result.count = selected.len() as u32;
        if is_soa {
            // GPU-direct: slice the decoded SoA coords for selected rows (no WKB parse).
            if soa_point {
                result.geom_kind = 1;
                let mut positions = Vec::with_capacity(selected.len() * 2);
                for &r in &selected { let r = r as usize; positions.push(soa_coords[r * 2]); positions.push(soa_coords[r * 2 + 1]); }
                result.positions = positions;
            } else {
                result.geom_kind = 3;
                let mut positions: Vec<f64> = Vec::new();
                let mut line_starts: Vec<u32> = vec![0];
                for &r in &selected {
                    let r = r as usize;
                    let a = soa_offs[r] as usize * 2;
                    let b = soa_offs[r + 1] as usize * 2;
                    positions.extend_from_slice(&soa_coords[a..b]);
                    line_starts.push((positions.len() / 2) as u32);
                }
                result.positions = positions;
                result.line_starts = line_starts;
            }
        } else {
            let gk = sniff_kind(&wkb, &offs);
            result.geom_kind = gk;
            match gk {
                1 => { result.positions = transcode::points_to_interleaved_for(&wkb, &offs, &selected); }
                2 => {
                    let (p, ring, poly) = transcode::polygons_to_binary_for(&wkb, &offs, &selected);
                    result.positions = p; result.ring_starts = ring; result.poly_starts = poly;
                }
                _ => {
                    let (p, starts) = transcode::lines_to_path_for(&wkb, &offs, &selected);
                    result.positions = p; result.line_starts = starts;
                }
            }
        }

        // Gather the requested attribute for selected rows.
        result.attr_kind = attr_kind;
        if attr_kind == 1 {
            for &r in &selected {
                let r = r as usize;
                result.attr_buffer.extend_from_slice(&attr_utf8_buf[attr_utf8_offs[r] as usize..attr_utf8_offs[r + 1] as usize]);
                result.attr_offsets.push(result.attr_buffer.len() as u32);
            }
        } else if attr_kind == 2 {
            for &r in &selected { result.attr_f64.push(*attr_num.get(r as usize).unwrap_or(&f64::NAN)); }
        }
        Ok(result)
    }
}

fn extend_f64(a: &dyn Array, out: &mut Vec<f64>) -> Result<(), JsValue> {
    let p = a.as_any().downcast_ref::<PrimitiveArray<f64>>().ok_or_else(|| err("visibility column is not float64"))?;
    out.extend_from_slice(p.values());
    Ok(())
}

fn push_bbox(st: &StructArray, out: &mut Vec<f64>) -> Result<(), JsValue> {
    let fields = st.values();
    let names: Vec<&str> = match st.data_type() {
        arrow2::datatypes::DataType::Struct(fs) => fs.iter().map(|f| f.name.as_str()).collect(),
        _ => return Err(err("bad bbox struct")),
    };
    let col = |w: &str| names.iter().position(|n| *n == w).and_then(|i| fields[i].as_any().downcast_ref::<PrimitiveArray<f64>>());
    let (a, b, c, d) = (col("xmin").ok_or_else(|| err("xmin"))?, col("ymin").ok_or_else(|| err("ymin"))?, col("xmax").ok_or_else(|| err("xmax"))?, col("ymax").ok_or_else(|| err("ymax"))?);
    for i in 0..st.len() { out.push(a.value(i)); out.push(b.value(i)); out.push(c.value(i)); out.push(d.value(i)); }
    Ok(())
}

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

fn sniff_kind(wkb: &[u8], offs: &[u32]) -> u8 {
    if offs.len() < 2 { return 0; }
    let w = &wkb[offs[0] as usize..offs[1] as usize];
    if w.len() < 5 { return 0; }
    let le = w[0] == 1;
    let t = if le { u32::from_le_bytes(w[1..5].try_into().unwrap()) } else { u32::from_be_bytes(w[1..5].try_into().unwrap()) };
    match (t & 0x7fffffff) % 1000 { 1 | 4 => 1, 3 | 6 => 2, _ => 0 }
}

fn bbox_col_from_geo(geo_json: &str) -> Option<String> {
    let geo: Value = serde_json::from_str(geo_json).ok()?;
    let primary = geo.get("primary_column")?.as_str()?;
    geo.get("columns")?.get(primary)?.get("covering")?.get("bbox")?.get("xmin")?
        .as_array()?.first()?.as_str().map(|s| s.to_string())
}

fn vis_cols_from_geo_lod(geo_lod_json: &str) -> (String, String) {
    let dflt = ("vis_min_scale".to_string(), "vis_max_scale".to_string());
    let v: Value = match serde_json::from_str(geo_lod_json) { Ok(v) => v, Err(_) => return dflt };
    let vc = v.get("selection_levels").and_then(|a| a.as_array()).and_then(|a| a.first()).and_then(|s| s.get("visibility_columns"));
    match vc {
        Some(o) => (
            o.get("min").and_then(|x| x.as_str()).unwrap_or("vis_min_scale").to_string(),
            o.get("max").and_then(|x| x.as_str()).unwrap_or("vis_max_scale").to_string(),
        ),
        None => dflt,
    }
}

#[wasm_bindgen]
pub struct StreamResult {
    count: u32,
    geom_kind: u8,
    positions: Vec<f64>,
    line_starts: Vec<u32>,
    ring_starts: Vec<u32>,
    poly_starts: Vec<u32>,
    attr_kind: u8,
    attr_buffer: Vec<u8>,
    attr_offsets: Vec<u32>,
    attr_f64: Vec<f64>,
}

impl StreamResult {
    fn empty() -> StreamResult {
        StreamResult {
            count: 0, geom_kind: 0, positions: Vec::new(), line_starts: vec![0],
            ring_starts: vec![0], poly_starts: vec![0], attr_kind: 0,
            attr_buffer: Vec::new(), attr_offsets: vec![0], attr_f64: Vec::new(),
        }
    }
}

#[wasm_bindgen]
impl StreamResult {
    #[wasm_bindgen(getter)]
    pub fn count(&self) -> u32 { self.count }
    #[wasm_bindgen(getter, js_name = geomKind)]
    pub fn geom_kind(&self) -> u8 { self.geom_kind }
    #[wasm_bindgen(getter)]
    pub fn positions(&self) -> Float64Array { Float64Array::from(self.positions.as_slice()) }
    #[wasm_bindgen(getter, js_name = startIndices)]
    pub fn start_indices(&self) -> Uint32Array { Uint32Array::from(self.line_starts.as_slice()) }
    #[wasm_bindgen(getter, js_name = primitivePolygonIndices)]
    pub fn ring_indices(&self) -> Uint32Array { Uint32Array::from(self.ring_starts.as_slice()) }
    #[wasm_bindgen(getter, js_name = polygonIndices)]
    pub fn polygon_indices(&self) -> Uint32Array { Uint32Array::from(self.poly_starts.as_slice()) }
    #[wasm_bindgen(getter, js_name = attrKind)]
    pub fn attr_kind(&self) -> u8 { self.attr_kind }
    #[wasm_bindgen(getter, js_name = attrBuffer)]
    pub fn attr_buffer(&self) -> Uint8Array { Uint8Array::from(self.attr_buffer.as_slice()) }
    #[wasm_bindgen(getter, js_name = attrOffsets)]
    pub fn attr_offsets(&self) -> Uint32Array { Uint32Array::from(self.attr_offsets.as_slice()) }
    #[wasm_bindgen(getter, js_name = attrF64)]
    pub fn attr_f64(&self) -> Float64Array { Float64Array::from(self.attr_f64.as_slice()) }
}
