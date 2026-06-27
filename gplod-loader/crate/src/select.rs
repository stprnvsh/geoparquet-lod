//! Scale / zoom selection helpers (format §4.7, §6.1).

/// Web-Mercator (WMTS GoogleMapsCompatible) scale denominator at a continuous zoom.
/// Larger denominator = coarser, matching the GP-LOD convention (§6.1).
pub fn zoom_to_scale(zoom: f64) -> f64 {
    559_082_264.0287178 / 2f64.powf(zoom)
}

/// Inverse: scale denominator -> continuous Web-Mercator zoom.
pub fn scale_to_zoom(scale: f64) -> f64 {
    (559_082_264.0287178 / scale).log2()
}

/// Tier-1 selection (no index): rows visible at scale `s` (`vis_min <= s < vis_max`, §6.1).
pub fn tier1_select(vis_min: &[f64], vis_max: &[f64], s: f64) -> Vec<u32> {
    let n = vis_min.len().min(vis_max.len());
    let mut out = Vec::new();
    for i in 0..n {
        if vis_min[i] <= s && s < vis_max[i] {
            out.push(i as u32);
        }
    }
    out
}

/// Tier-1 + viewport bbox filter (no embedded index path).
pub fn select_bbox_scale(
    bounds: &[f64], // flat [minx,miny,maxx,maxy, ...]
    vis_min: &[f64],
    vis_max: &[f64],
    qminx: f64,
    qminy: f64,
    qmaxx: f64,
    qmaxy: f64,
    s: f64,
) -> Vec<u32> {
    let n = vis_min.len().min(vis_max.len()).min(bounds.len() / 4);
    let mut out = Vec::new();
    for i in 0..n {
        let b = &bounds[i * 4..i * 4 + 4];
        let overlap = !(b[2] < qminx || b[0] > qmaxx || b[3] < qminy || b[1] > qmaxy);
        if overlap && vis_min[i] <= s && s < vis_max[i] {
            out.push(i as u32);
        }
    }
    out
}
