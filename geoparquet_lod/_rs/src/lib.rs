//! Rust simplification backends for GeoParquet-LOD.
//!
//! Thin pyo3 binding to the well-tested `geo` crate (quickcheck-fuzzed): Ramer–Douglas–Peucker
//! and Visvalingam–Whyatt (plain + topology-preserving).  Like the C++ backend, every function
//! takes a flat XY buffer and returns the *kept vertex indices*, so the Python caller preserves
//! any Z and rebuilds the exact geometry.  This is the extension point for the wider Rust
//! ecosystem — adding another crate's algorithm is one more `#[pyfunction]`.

use geo::{Coord, LineString};
use geo::{SimplifyIdx, SimplifyVwIdx};
use pyo3::prelude::*;

fn line_from_flat(xy: &[f64]) -> LineString<f64> {
    LineString(xy.chunks_exact(2).map(|c| Coord { x: c[0], y: c[1] }).collect())
}

/// Ramer–Douglas–Peucker, returning kept indices (geo `SimplifyIdx`).
#[pyfunction]
fn rdp_idx(xy: Vec<f64>, epsilon: f64) -> Vec<i64> {
    if xy.len() < 6 {
        return (0..(xy.len() / 2) as i64).collect();
    }
    line_from_flat(&xy).simplify_idx(&epsilon).into_iter().map(|i| i as i64).collect()
}

/// Visvalingam–Whyatt by effective area, returning kept indices (geo `SimplifyVwIdx`).
#[pyfunction]
fn vw_idx(xy: Vec<f64>, epsilon: f64) -> Vec<i64> {
    if xy.len() < 6 {
        return (0..(xy.len() / 2) as i64).collect();
    }
    line_from_flat(&xy).simplify_vw_idx(&epsilon).into_iter().map(|i| i as i64).collect()
}

// --- ordering keys (lindel: Hilbert + Morton) ------------------------------------------------
/// Hilbert u64 key per (x, y) grid point.  `bits` is informational (lindel uses the full width).
#[pyfunction]
fn hilbert_keys(xs: Vec<u32>, ys: Vec<u32>, _bits: u32) -> Vec<u64> {
    xs.iter().zip(ys.iter()).map(|(&x, &y)| lindel::hilbert_encode([x, y])).collect()
}

/// Morton / Z-order u64 key per (x, y) grid point.
#[pyfunction]
fn morton_keys(xs: Vec<u32>, ys: Vec<u32>) -> Vec<u64> {
    xs.iter().zip(ys.iter()).map(|(&x, &y)| lindel::morton_encode([x, y])).collect()
}

// --- DGGS cell ids (h3o, s2) — canonical ids, identical to the Python engines ----------------
/// H3 cell id (u64) per lon/lat at `resolution`.
#[pyfunction]
fn h3_cells(lon: Vec<f64>, lat: Vec<f64>, resolution: u8) -> PyResult<Vec<u64>> {
    let res = h3o::Resolution::try_from(resolution)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    let mut out = Vec::with_capacity(lon.len());
    for i in 0..lon.len() {
        let ll = h3o::LatLng::new(lat[i], lon[i])
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        out.push(u64::from(ll.to_cell(res)));
    }
    Ok(out)
}

/// S2 cell id (u64) per lon/lat at `level` (0..=30).
#[pyfunction]
fn s2_cells(lon: Vec<f64>, lat: Vec<f64>, level: u64) -> Vec<u64> {
    use s2::cellid::CellID;
    use s2::latlng::LatLng;
    lon.iter().zip(lat.iter()).map(|(&x, &y)| {
        let cid = CellID::from(LatLng::from_degrees(y, x));
        let cid = if level < 30 { cid.parent(level) } else { cid };
        cid.0
    }).collect()
}

#[pymodule]
fn _simplify_rs(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(rdp_idx, m)?)?;
    m.add_function(wrap_pyfunction!(vw_idx, m)?)?;
    m.add_function(wrap_pyfunction!(hilbert_keys, m)?)?;
    m.add_function(wrap_pyfunction!(morton_keys, m)?)?;
    m.add_function(wrap_pyfunction!(h3_cells, m)?)?;
    m.add_function(wrap_pyfunction!(s2_cells, m)?)?;
    m.add("engine", "rust geo/lindel/h3o/s2")?;
    Ok(())
}
