//! Bidirectional shortest paths in (conductor, polarity) space. The reverse
//! index refers to the original directed switches, never to invented edges.
use super::{index::Switch, Hop, Incoming, Occupancy};
use crate::fabric::{Graph, Net, Wire};
use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};

struct Front {
    // Zero means unseen. Separate zero-filled arrays avoid initializing a
    // predecessor and a nonzero cost for every unused wire and polarity.
    inverted_cost: Vec<u64>,
    via: Vec<Switch>,
    queue: BinaryHeap<Reverse<(u64, usize)>>,
    touched: Vec<usize>,
}

impl Front {
    fn new(wires: usize) -> Self {
        Self {
            inverted_cost: vec![0; 2 * wires],
            via: vec![(0, 0); 2 * wires],
            queue: BinaryHeap::new(),
            touched: Vec::new(),
        }
    }

    fn cost(&self, state: usize) -> u64 {
        !self.inverted_cost[state]
    }

    fn clear(&mut self) {
        for index in self.touched.drain(..) {
            self.inverted_cost[index] = 0;
        }
        self.queue.clear();
    }

    fn relax(&mut self, state: usize, cost: u64, via: Switch) -> bool {
        let current = self.cost(state);
        if cost >= current {
            return false;
        }
        if current == u64::MAX {
            self.touched.push(state);
        }
        self.inverted_cost[state] = !cost;
        self.via[state] = via;
        self.queue.push(Reverse((cost, state)));
        true
    }

    fn follow(&self, graph: &Graph, mut state: usize, reverse: bool, path: &mut Vec<Hop>) {
        while self.cost(state) != 0 {
            let (from, index) = self.via[state];
            let edge = graph.edges[from as usize][index as usize];
            path.push((from, index as usize));
            let previous = if reverse { edge.to } else { from };
            state = 2 * previous as usize + ((state & 1) ^ usize::from(edge.invert));
        }
    }
}

pub(super) struct Search<'a> {
    incoming: &'a Incoming<'a>,
    forward: Front,
    backward: Front,
}

impl<'a> Search<'a> {
    pub(super) fn new(incoming: &'a Incoming<'a>, wires: usize) -> Self {
        Self {
            incoming,
            forward: Front::new(wires),
            backward: Front::new(wires),
        }
    }

    fn shortest(
        &mut self,
        usage: &Occupancy<'_>,
        net: Net,
        trunk: &[Wire],
        sink: Wire,
        blocked: &[Hop],
    ) -> Option<Vec<Hop>> {
        self.forward.clear();
        self.backward.clear();
        for &wire in trunk {
            let phase = usage.wires[wire as usize].branch == 2;
            self.forward
                .relax(2 * wire as usize + usize::from(phase), 0, (0, 0));
        }
        self.backward.relax(2 * sink as usize, 0, (0, 0));
        let mut best = u64::MAX;
        let mut meeting = None;
        let graph = usage.graph;
        while let (Some(&Reverse((left, _))), Some(&Reverse((right, _)))) =
            (self.forward.queue.peek(), self.backward.queue.peek())
        {
            if left + right >= best {
                break;
            }
            let reverse = right < left;
            let (front, other) = if reverse {
                (&mut self.backward, &self.forward)
            } else {
                (&mut self.forward, &self.backward)
            };
            let Reverse((cost, state)) = front.queue.pop().unwrap();
            if cost != front.cost(state) {
                continue;
            }
            let wire = (state / 2) as Wire;
            let mut visit = |from: Wire, index: usize| {
                let edge = graph.edges[from as usize][index];
                let next = if reverse { from } else { edge.to };
                let phase = ((state & 1) != 0) ^ edge.invert;
                let load = &usage.wires[next as usize];
                if load.terminal.is_some_and(|owner| owner != net || phase)
                    || (load.branch != 0 && (!reverse || phase != (load.branch == 2)))
                    || blocked.contains(&(from, index))
                {
                    return;
                }
                let Some(step) = usage.step_cost(edge) else {
                    return;
                };
                let code = 2 * next as usize + usize::from(phase);
                let distance = cost + u64::from(step);
                if front.relax(code, distance, (from, index as u32)) {
                    let sum = distance.saturating_add(other.cost(code));
                    if sum < best {
                        best = sum;
                        meeting = Some(code);
                    }
                }
            };
            if reverse {
                for &(from, index) in self.incoming.at(wire) {
                    visit(from, index as usize);
                }
            } else {
                for index in 0..graph.edges[wire as usize].len() {
                    visit(wire, index);
                }
            }
        }
        let state = meeting?;
        let mut path = Vec::new();
        self.forward.follow(graph, state, false, &mut path);
        path.reverse();
        self.backward.follow(graph, state, true, &mut path);
        Some(path)
    }

    pub(super) fn branch(
        &mut self,
        usage: &Occupancy<'_>,
        net: Net,
        trunk: &[Wire],
        sink: Wire,
    ) -> Option<Vec<Hop>> {
        // A simple path in polarity space can still revisit a physical wire,
        // or choose two mutually exclusive modes of a shared selector. Split
        // each conflict into two searches, forbidding one of its switches.
        let mut alternatives = vec![vec![]];
        for _ in 0..32 {
            let blocked = alternatives.pop()?;
            if let Some(path) = self.shortest(usage, net, trunk, sink, &blocked) {
                let Some((a, b)) = conflict(usage.graph, &path) else {
                    return Some(path);
                };
                let mut without_a = blocked;
                if a != b {
                    let mut without_b = without_a.clone();
                    without_b.push(b);
                    alternatives.push(without_b);
                }
                without_a.push(a);
                alternatives.push(without_a);
            }
        }
        None
    }
}

fn conflict(graph: &Graph, path: &[Hop]) -> Option<(Hop, Hop)> {
    let mut incoming = HashMap::new();
    let mut writes = HashMap::new();
    for &(from, index) in path {
        let edge = graph.edges[from as usize][index];
        let hop = (from, index);
        if let Some(previous) = incoming.insert(edge.to, hop) {
            return Some((previous, hop));
        }
        for &w in graph.settings(edge) {
            if let Some(&previous) = writes.get(&(w ^ 1)) {
                return Some((previous, hop));
            }
            writes.insert(w, hop);
        }
    }
    None
}
