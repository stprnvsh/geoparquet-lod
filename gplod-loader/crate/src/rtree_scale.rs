//! Parse + descend the baked `rtree_scale` index (format spec §7.4.1).
//!
//! Static, packed, bottom-up R-tree over 3D boxes (minx,miny,maxx,maxy,min_scale,max_scale).
//! Positional child mapping (no child pointers): children of node `i` on level `L` are the
//! contiguous run `[i*node_size, min((i+1)*node_size, count(L-1)))` on level `L-1`.
//! A node is descended iff its spatial box overlaps the query AND `min_scale <= S < max_scale`.

/// A parsed rtree_scale: levels bottom-up, level 0 = leaves (in row order = leaf index).
pub struct ParsedTree {
    pub num_items: u32,
    pub node_size: u32,
    pub num_levels: u32,
    #[allow(dead_code)]
    pub coord_type: u32,
    #[allow(dead_code)]
    pub scale_type: u32,
    /// `levels[L][i] = [minx, miny, maxx, maxy, min_scale, max_scale]`
    pub levels: Vec<Vec<[f64; 6]>>,
}

fn rd_u64(b: &[u8], o: usize) -> u64 {
    u64::from_le_bytes(b[o..o + 8].try_into().unwrap())
}
fn rd_u32(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes(b[o..o + 4].try_into().unwrap())
}
fn rd_f64(b: &[u8], o: usize) -> f64 {
    f64::from_le_bytes(b[o..o + 8].try_into().unwrap())
}
fn rd_f32(b: &[u8], o: usize) -> f64 {
    f32::from_le_bytes(b[o..o + 4].try_into().unwrap()) as f64
}

impl ParsedTree {
    /// Parse a serialized rtree_scale payload (after the 16-byte GPLD blob header).
    pub fn parse(payload: &[u8]) -> Option<ParsedTree> {
        if payload.len() < 24 {
            return None;
        }
        let num_items = rd_u64(payload, 0) as u32;
        let node_size = rd_u32(payload, 8);
        let num_levels = rd_u32(payload, 12);
        let coord_type = rd_u32(payload, 16);
        let scale_type = rd_u32(payload, 20);
        let coord_size = if coord_type == 0 { 8 } else { 4 };
        let scale_size = if scale_type == 0 { 8 } else { 4 };
        let rec_size = 4 * coord_size + 2 * scale_size;

        let mut pos = 24usize;
        let mut levels: Vec<Vec<[f64; 6]>> = Vec::with_capacity(num_levels as usize);
        for _ in 0..num_levels {
            if pos + 8 > payload.len() {
                return None;
            }
            let count = rd_u64(payload, pos) as usize;
            pos += 8;
            let mut level = Vec::with_capacity(count);
            for _ in 0..count {
                if pos + rec_size > payload.len() {
                    return None;
                }
                let rec = &payload[pos..pos + rec_size];
                pos += rec_size;
                let mut v = [0f64; 6];
                let mut o = 0usize;
                for k in 0..4 {
                    v[k] = if coord_type == 0 { rd_f64(rec, o) } else { rd_f32(rec, o) };
                    o += coord_size;
                }
                for k in 0..2 {
                    v[4 + k] = if scale_type == 0 { rd_f64(rec, o) } else { rd_f32(rec, o) };
                    o += scale_size;
                }
                level.push(v);
            }
            levels.push(level);
        }
        Some(ParsedTree { num_items, node_size, num_levels, coord_type, scale_type, levels })
    }

    /// Row positions overlapping the query rectangle and visible at scale `s`
    /// (`min_scale <= s < max_scale`, half-open per §4.7).  Returns sorted indices.
    pub fn query(&self, qminx: f64, qminy: f64, qmaxx: f64, qmaxy: f64, s: f64) -> Vec<u32> {
        let mut out = Vec::new();
        if self.num_items == 0 || self.levels.is_empty() {
            return out;
        }
        let ns = self.node_size as usize;
        let top = (self.num_levels - 1) as usize;
        // Iterative descent from the root.
        let mut stack: Vec<(usize, usize)> = vec![(top, 0)];
        while let Some((level, idx)) = stack.pop() {
            let n = self.levels[level][idx];
            let spatial = !(n[2] < qminx || n[0] > qmaxx || n[3] < qminy || n[1] > qmaxy);
            let scale = n[4] <= s && s < n[5];
            if !(spatial && scale) {
                continue;
            }
            if level == 0 {
                out.push(idx as u32);
            } else {
                let child = level - 1;
                let cnt = self.levels[child].len();
                let start = idx * ns;
                let end = ((idx + 1) * ns).min(cnt);
                for c in start..end {
                    stack.push((child, c));
                }
            }
        }
        out.sort_unstable();
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // Build a tiny tree by hand to check descent against brute force.
    fn serialize(leaves: &[[f64; 6]], node_size: usize) -> Vec<u8> {
        // bottom-up build
        let mut levels: Vec<Vec<[f64; 6]>> = vec![leaves.to_vec()];
        while levels.last().unwrap().len() > 1 {
            let child = levels.last().unwrap();
            let np = (child.len() + node_size - 1) / node_size;
            let mut parents = Vec::with_capacity(np);
            for p in 0..np {
                let g = &child[p * node_size..((p + 1) * node_size).min(child.len())];
                let mut b = [g[0][0], g[0][1], g[0][2], g[0][3], g[0][4], g[0][5]];
                for x in g {
                    b[0] = b[0].min(x[0]);
                    b[1] = b[1].min(x[1]);
                    b[2] = b[2].max(x[2]);
                    b[3] = b[3].max(x[3]);
                    b[4] = b[4].min(x[4]);
                    b[5] = b[5].max(x[5]);
                }
                parents.push(b);
            }
            levels.push(parents);
        }
        let mut out = Vec::new();
        out.extend_from_slice(&(leaves.len() as u64).to_le_bytes());
        out.extend_from_slice(&(node_size as u32).to_le_bytes());
        out.extend_from_slice(&(levels.len() as u32).to_le_bytes());
        out.extend_from_slice(&0u32.to_le_bytes()); // coord f64
        out.extend_from_slice(&0u32.to_le_bytes()); // scale f64
        for level in &levels {
            out.extend_from_slice(&(level.len() as u64).to_le_bytes());
            for v in level {
                for k in 0..6 {
                    out.extend_from_slice(&v[k].to_le_bytes());
                }
            }
        }
        out
    }

    #[test]
    fn descent_matches_brute_force() {
        let leaves: Vec<[f64; 6]> = (0..50)
            .map(|i| {
                let x = (i % 7) as f64;
                let y = (i / 7) as f64;
                let vmax = if i % 3 == 0 { 1e6 } else { 1e4 };
                [x, y, x + 0.5, y + 0.5, 1.0, vmax]
            })
            .collect();
        let payload = serialize(&leaves, 8);
        let tree = ParsedTree::parse(&payload).unwrap();
        for &s in &[1.0, 5e3, 5e5] {
            let q = (1.0, 1.0, 4.0, 4.0);
            let got = tree.query(q.0, q.1, q.2, q.3, s);
            let mut exp: Vec<u32> = leaves
                .iter()
                .enumerate()
                .filter(|(_, l)| {
                    !(l[2] < q.0 || l[0] > q.2 || l[3] < q.1 || l[1] > q.3)
                        && l[4] <= s && s < l[5]
                })
                .map(|(i, _)| i as u32)
                .collect();
            exp.sort_unstable();
            assert_eq!(got, exp, "scale {s}");
        }
    }
}
