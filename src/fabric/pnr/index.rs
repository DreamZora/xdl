//! Reverse adjacency borrows the original outgoing rows. No switch is copied,
//! renumbered or made bidirectional.
use crate::fabric::{Graph, Wire};

pub(super) type Switch = (Wire, u32);

/// An index over one immutable, validated device graph. Shared by candidate
/// searches and the final configuration check, never by different graphs.
pub struct Incoming<'graph> {
    graph: &'graph Graph,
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
            starts,
            links,
        }
    }

    pub(in crate::fabric) fn check_graph(&self, graph: &Graph) -> Result<(), String> {
        if !std::ptr::eq(graph, self.graph) {
            return Err("switch index belongs to a different graph".into());
        }
        Ok(())
    }

    pub fn len(&self) -> usize {
        self.links.len()
    }

    pub fn is_empty(&self) -> bool {
        self.links.is_empty()
    }

    /// (source wire, outgoing ordinal), in reverse source/ordinal order.
    pub fn at(&self, wire: Wire) -> &[(Wire, u32)] {
        let w = wire as usize;
        &self.links[self.starts[w]..self.starts[w + 1]]
    }
}
