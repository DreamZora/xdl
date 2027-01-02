//! Reverse adjacency borrows the original outgoing rows. No switch is copied,
//! renumbered or made bidirectional.
use crate::fabric::{Graph, Wire};
use std::collections::BTreeMap;
use std::sync::Arc;

pub(super) type Switch = (Wire, u32);

/// An index over one immutable, validated device graph. Shared by candidate
/// searches and the final configuration check, never by different graphs.
pub struct Incoming<'graph> {
    graph: &'graph Graph,
    rows: Arc<Rows>,
    // A request may exclude a switch but cannot remove it from the
    // electrical graph. In particular, an unused selector can still be on.
    pub(in crate::fabric) disabled: BTreeMap<super::Hop, &'graph str>,
}

struct Rows {
    starts: Vec<usize>,
    links: Vec<Switch>,
}

impl<'graph> Incoming<'graph> {
    pub fn new(graph: &'graph Graph) -> Self {
        let mut starts = vec![0; graph.edges.len() + 1];
        for edge in graph.edges.iter().flatten() {
            starts[edge.to as usize] += 1;
        }
        let mut end = 0;
        for pos in &mut starts {
            end += *pos;
            *pos = end;
        }
        // Filling each row backwards preserves the router's historical tie
        // order. After filling, the end cursors are the row starts.
        let mut links = vec![(0, 0); end];
        for (from, edges) in graph.edges.iter().enumerate() {
            for (index, edge) in edges.iter().enumerate() {
                let pos = &mut starts[edge.to as usize];
                *pos -= 1;
                links[*pos] = (from as Wire, index as u32);
            }
        }
        Self {
            graph,
            rows: Arc::new(Rows { starts, links }),
            disabled: BTreeMap::new(),
        }
    }

    pub(in crate::fabric) fn with_disabled(
        &self,
        disabled: BTreeMap<super::Hop, &'graph str>,
    ) -> Self {
        Self {
            graph: self.graph,
            rows: Arc::clone(&self.rows),
            disabled,
        }
    }

    pub(in crate::fabric) fn check_graph(&self, graph: &Graph) -> Result<(), String> {
        if !std::ptr::eq(graph, self.graph) {
            return Err("switch index belongs to a different graph".into());
        }
        Ok(())
    }

    pub fn len(&self) -> usize {
        self.rows.links.len()
    }

    pub fn is_empty(&self) -> bool {
        self.rows.links.is_empty()
    }

    /// Board exclusions are constraints, not removed edges. External
    /// solvers can use the original ordinal in both search directions.
    pub fn disabled_switch(&self, from: Wire, index: usize) -> Option<&'graph str> {
        self.disabled.get(&(from, index)).copied()
    }

    /// (source wire, outgoing ordinal), in reverse source/ordinal order.
    pub fn at(&self, wire: Wire) -> &[(Wire, u32)] {
        let w = wire as usize;
        &self.rows.links[self.rows.starts[w]..self.rows.starts[w + 1]]
    }
}
