//! Some switch graphs split a single characterized span into a selector
//! and a structural step. The latter has no separate propagation value.
use super::Graph;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Composite {
    /// Sorted, nonoverlapping (first edge, count) ranges, grouped by source
    /// wire in ascending order and then by the wire's existing edge order.
    pub previous: Vec<(u32, u32)>,
    pub next: Vec<(u32, u32)>,
}

#[derive(Clone, Copy, Default, Eq, PartialEq)]
pub(super) enum Owner {
    #[default]
    Independent,
    Previous,
    Next,
}

#[derive(Default)]
pub(super) struct Index {
    starts: Vec<usize>,
    owners: Vec<Owner>,
}

impl Index {
    pub fn read(graph: &Graph, model: &Composite) -> Result<Self, String> {
        if model.previous.is_empty() && model.next.is_empty() {
            return Ok(Self::default());
        }
        let mut size = 0;
        let mut starts = Vec::with_capacity(graph.edges.len());
        for edges in &graph.edges {
            starts.push(size);
            size += edges.len();
        }
        let mut owners = vec![Owner::Independent; size];
        for (ranges, direction) in [
            (&model.previous, Owner::Previous),
            (&model.next, Owner::Next),
        ] {
            let mut end = 0;
            for &(start, count) in ranges {
                let start = start as usize;
                let count = count as usize;
                if count == 0 || start < end || start > size || count > size - start {
                    return Err(format!(
                        "invalid composite timing range at {start}, count {count}"
                    ));
                }
                end = start + count;
                for owner in &mut owners[start..end] {
                    if *owner != Owner::Independent {
                        return Err(format!("overlapping composite timing range at {start}"));
                    }
                    *owner = direction;
                }
            }
        }
        for (index, (edge, &owner)) in graph.edges.iter().flatten().zip(&owners).enumerate() {
            if owner != Owner::Independent && edge.delay_ps != 0 {
                return Err(format!("composite timing would hide measured edge {index}"));
            }
        }
        Ok(Self { starts, owners })
    }

    pub fn get(&self, from: u32, id: usize) -> Owner {
        self.starts
            .get(from as usize)
            .map_or(Owner::Independent, |&start| self.owners[start + id])
    }
}
