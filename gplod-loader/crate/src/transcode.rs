//! Zero-copy WKB -> GPU-ready binary transcode (deck.gl binary attribute format).
//!
//! Points  -> interleaved `[x0,y0,x1,y1,...]` (ScatterplotLayer).
//! Lines   -> flat positions + per-feature `startIndices` (n+1) (PathLayer binary).
//! Polygons-> flat positions + ring `startIndices` + polygon `startIndices` (PolygonLayer/SolidPolygon).

struct Cur<'a> {
    b: &'a [u8],
    p: usize,
}
impl<'a> Cur<'a> {
    fn new(b: &'a [u8]) -> Self {
        Cur { b, p: 0 }
    }
    fn u8(&mut self) -> Option<u8> {
        let v = *self.b.get(self.p)?;
        self.p += 1;
        Some(v)
    }
    fn u32(&mut self, le: bool) -> Option<u32> {
        let a: [u8; 4] = self.b.get(self.p..self.p + 4)?.try_into().ok()?;
        self.p += 4;
        Some(if le { u32::from_le_bytes(a) } else { u32::from_be_bytes(a) })
    }
    fn f64(&mut self, le: bool) -> Option<f64> {
        let a: [u8; 8] = self.b.get(self.p..self.p + 8)?.try_into().ok()?;
        self.p += 8;
        Some(if le { f64::from_le_bytes(a) } else { f64::from_be_bytes(a) })
    }
}

/// (dims, base_type) from a WKB type code (handles Z/M/SRID flag conventions).
fn type_info(t: u32) -> (usize, u32) {
    // ISO WKB: +1000 Z, +2000 M, +3000 ZM.  EWKB: high bit flags.
    let base = t % 1000;
    let iso = t / 1000; // 0,1(Z),2(M),3(ZM)
    let ewkb_z = (t & 0x8000_0000) != 0;
    let ewkb_m = (t & 0x4000_0000) != 0;
    let dims = if iso == 3 || (ewkb_z && ewkb_m) {
        4
    } else if iso == 1 || iso == 2 || ewkb_z || ewkb_m {
        3
    } else {
        2
    };
    (dims, base)
}

fn read_coords_into(c: &mut Cur, le: bool, npts: u32, dims: usize, out: &mut Vec<f64>) -> Option<()> {
    for _ in 0..npts {
        let x = c.f64(le)?;
        let y = c.f64(le)?;
        for _ in 2..dims {
            c.f64(le)?; // skip Z/M
        }
        out.push(x);
        out.push(y);
    }
    Some(())
}

/// Append all line vertices of one WKB geometry (LineString / MultiLineString) to `out`.
fn walk_line(c: &mut Cur, out: &mut Vec<f64>) -> Option<()> {
    let le = c.u8()? == 1;
    let (dims, base) = type_info(c.u32(le)?);
    match base {
        2 => {
            let n = c.u32(le)?;
            read_coords_into(c, le, n, dims, out)?;
        }
        5 => {
            let ng = c.u32(le)?;
            for _ in 0..ng {
                walk_line(c, out)?;
            }
        }
        _ => {}
    }
    Some(())
}

/// Extract the single (x,y) of a WKB Point.
pub fn point_xy(wkb: &[u8]) -> Option<(f64, f64)> {
    let mut c = Cur::new(wkb);
    let le = c.u8()? == 1;
    let (dims, base) = type_info(c.u32(le)?);
    if base != 1 {
        return None;
    }
    let x = c.f64(le)?;
    let y = c.f64(le)?;
    let _ = dims;
    Some((x, y))
}

// ── Indexed variants: transcode only the selected rows (gather happens in WASM) ──

pub fn points_to_interleaved_for(wkb_buf: &[u8], offsets: &[u32], idx: &[u32]) -> Vec<f64> {
    let mut out = Vec::with_capacity(idx.len() * 2);
    for &i in idx {
        let i = i as usize;
        if i + 1 >= offsets.len() {
            continue;
        }
        let (s, e) = (offsets[i] as usize, offsets[i + 1] as usize);
        if let Some(w) = wkb_buf.get(s..e) {
            if let Some((x, y)) = point_xy(w) {
                out.push(x);
                out.push(y);
                continue;
            }
        }
        out.push(f64::NAN);
        out.push(f64::NAN);
    }
    out
}

pub fn lines_to_path_for(wkb_buf: &[u8], offsets: &[u32], idx: &[u32]) -> (Vec<f64>, Vec<u32>) {
    let mut positions: Vec<f64> = Vec::new();
    let mut starts: Vec<u32> = Vec::with_capacity(idx.len() + 1);
    starts.push(0);
    for &i in idx {
        let i = i as usize;
        if i + 1 < offsets.len() {
            let (s, e) = (offsets[i] as usize, offsets[i + 1] as usize);
            if let Some(w) = wkb_buf.get(s..e) {
                let mut c = Cur::new(w);
                let _ = walk_line(&mut c, &mut positions);
            }
        }
        starts.push((positions.len() / 2) as u32);
    }
    (positions, starts)
}

pub fn polygons_to_binary_for(
    wkb_buf: &[u8],
    offsets: &[u32],
    idx: &[u32],
) -> (Vec<f64>, Vec<u32>, Vec<u32>) {
    let mut positions: Vec<f64> = Vec::new();
    let mut ring_lens: Vec<u32> = Vec::new();
    let mut poly_ring_counts: Vec<u32> = Vec::with_capacity(idx.len());
    for &i in idx {
        let i = i as usize;
        let mut rings = 0usize;
        if i + 1 < offsets.len() {
            let (s, e) = (offsets[i] as usize, offsets[i + 1] as usize);
            if let Some(w) = wkb_buf.get(s..e) {
                let mut c = Cur::new(w);
                rings = walk_polygon(&mut c, &mut positions, &mut ring_lens).unwrap_or(0);
            }
        }
        poly_ring_counts.push(rings as u32);
    }
    let mut ring_starts: Vec<u32> = Vec::with_capacity(ring_lens.len() + 1);
    ring_starts.push(0);
    let mut acc = 0u32;
    for l in &ring_lens {
        acc += *l;
        ring_starts.push(acc);
    }
    let mut poly_starts: Vec<u32> = Vec::with_capacity(idx.len() + 1);
    poly_starts.push(0);
    let mut racc = 0u32;
    for rc in &poly_ring_counts {
        racc += *rc;
        poly_starts.push(racc);
    }
    (positions, ring_starts, poly_starts)
}

/// Walk one polygon WKB, appending ring vertices and recording ring lengths.
fn walk_polygon(c: &mut Cur, out: &mut Vec<f64>, ring_lens: &mut Vec<u32>) -> Option<usize> {
    let le = c.u8()? == 1;
    let (dims, base) = type_info(c.u32(le)?);
    let mut rings = 0usize;
    match base {
        3 => {
            let nr = c.u32(le)?;
            for _ in 0..nr {
                let npts = c.u32(le)?;
                read_coords_into(c, le, npts, dims, out)?;
                ring_lens.push(npts);
                rings += 1;
            }
        }
        6 => {
            let ng = c.u32(le)?;
            for _ in 0..ng {
                rings += walk_polygon(c, out, ring_lens)?;
            }
        }
        _ => {}
    }
    Some(rings)
}

