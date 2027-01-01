//! Visit columns and, within each column, rows in increasing distance.
//! Each row groups all sites with identical coordinates (and input pressure).
use super::{position, Point, Site};
use std::ops::Range;

struct Band {
    coordinate: i32,
    children: Range<usize>,
}

// Merge the two sorted walks away from an arbitrary fractional goal.
fn nearest(bands: &[Band], goal: f64) -> impl Iterator<Item = (&Band, f64)> {
    let split = bands.partition_point(|band| f64::from(band.coordinate) < goal);
    let mut lower = bands[..split].iter().rev().peekable();
    let mut upper = bands[split..].iter().peekable();
    std::iter::from_fn(move || {
        let distance = |band: &&Band| (f64::from(band.coordinate) - goal).abs();
        let left = lower.peek().map_or(f64::INFINITY, distance);
        let right = upper.peek().map_or(f64::INFINITY, distance);
        if left < right {
            lower.next().map(|band| (band, left))
        } else {
            upper.next().map(|band| (band, right))
        }
    })
}

#[derive(Default)]
pub(super) struct Candidates {
    pub(super) indices: Vec<usize>,
    pub(super) demand: usize,
    columns: Vec<Band>,
    rows: Vec<Band>,
}

impl Candidates {
    pub(super) fn prepare(&mut self, sites: &[Site]) {
        // Pads and seldom-used macros cannot amortize sorting the group.
        if self.demand < 4 || self.indices.len() < 64 {
            return;
        }
        self.indices
            .sort_unstable_by_key(|&i| (sites[i].x, sites[i].y, i));
        let mut start = 0;
        for column in self.indices.chunk_by(|&a, &b| sites[a].x == sites[b].x) {
            let first = self.rows.len();
            for row in column.chunk_by(|&a, &b| sites[a].y == sites[b].y) {
                self.rows.push(Band {
                    coordinate: sites[row[0]].y,
                    children: start..start + row.len(),
                });
                start += row.len();
            }
            self.columns.push(Band {
                coordinate: sites[column[0]].x,
                children: first..self.rows.len(),
            });
        }
    }

    /// The visitor returns its best *legal* cost. Pressure and jitter can
    /// only add to the distance. Keep equality: a smaller site ID may tie.
    pub(super) fn visit(
        &self,
        sites: &[Site],
        goal: Point,
        mut inspect: impl FnMut(&[usize], f64) -> f64,
    ) {
        if self.columns.is_empty() {
            for index in &self.indices {
                let (x, y) = position(&sites[*index]);
                inspect(
                    std::slice::from_ref(index),
                    (x - goal.0).abs() + (y - goal.1).abs(),
                );
            }
            return;
        }

        let mut bound = f64::INFINITY;
        for (column, dx) in nearest(&self.columns, goal.0) {
            if dx > bound {
                break;
            }
            for (row, dy) in nearest(&self.rows[column.children.clone()], goal.1) {
                let distance = dx + dy;
                if distance > bound {
                    break;
                }
                bound = inspect(&self.indices[row.children.clone()], distance);
            }
        }
    }
}
