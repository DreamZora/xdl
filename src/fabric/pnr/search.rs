//! Bidirectional shortest paths in (conductor, polarity) space. The reverse
//! index refers to the original directed switches, never to invented edges.
use super::{Hop, Occupancy};
use crate::fabric::{Graph, Net, Wire};
use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};

type Switch = (Wire, u32);

struct Incoming {
    starts: Vec<usize>,
    links: Vec<Switch>,
}

impl Incoming {
    fn new(graph: &Graph) -> Self {
        let mut starts = vec![0; graph.edges.len() + 1];
        for edge in graph.edges.iter().flatten() {
            starts[edge.to as usize] += 1;
        }
        let mut end = 0;
        for pos in &mut starts {
            end += *pos;
            *pos = end;
        }
        let mut links = vec![(0, 0); end];
        for (from, edges) in graph.edges.iter().enumerate() {
            for (index, edge) in edges.iter().enumerate() {
                let pos = &mut starts[edge.to as usize];
                *pos -= 1;
                links[*pos] = (from as Wire, index as u32);
            }
        }
        Self { starts, links }
    }

    fn at(&self, wire: Wire) -> &[Switch] {
        let w = wire as usize;
        &self.links[self.starts[w]..self.starts[w + 1]]
    }
}

#[derive(Clone, Copy)]
struct Visit {
    cost: u64,
    via: Switch,
}

struct Front {
    reach: Vec<Visit>,
    queue: BinaryHeap<Reverse<(u64, usize)>>,
    touched: Vec<usize>,
}

impl Front {
    fn new(wires: usize) -> Self {
        let unseen = Visit {
            cost: u64::MAX,
            via: (0, 0),
        };
        Self {
            reach: vec![unseen; 2 * wires],
            queue: BinaryHeap::new(),
            touched: Vec::new(),
        }
    }

    fn clear(&mut self) {
        for index in self.touched.drain(..) {
            self.reach[index].cost = u64::MAX;
        }
        self.queue.clear();
    }

    fn relax(&mut self, state: usize, cost: u64, via: Switch) -> bool {
        let current = &mut self.reach[state];
        if cost >= current.cost {
            return false;
        }
        if current.cost == u64::MAX {
            self.touched.push(state);
        }
        *current = Visit { cost, via };
        self.queue.push(Reverse((cost, state)));
        true
    }

    fn follow(&self, graph: &Graph, mut state: usize, reverse: bool, path: &mut Vec<Hop>) {
        while self.reach[state].cost != 0 {
            let (from, index) = self.reach[state].via;
            let edge = graph.edges[from as usize][index as usize];
            path.push((from, index as usize));
            let previous = if reverse { edge.to } else { from };
            state = 2 * previous as usize + ((state & 1) ^ usize::from(edge.invert));
        }
    }
}

pub(super) struct Search {
    incoming: Incoming,
    forward: Front,
    backward: Front,
}

impl Search {
    pub(super) fn new(graph: &Graph) -> Self {
        Self {
            incoming: Incoming::new(graph),
            forward: Front::new(graph.edges.len()),
            backward: Front::new(graph.edges.len()),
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
            if cost != front.reach[state].cost {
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
                    let sum = distance.saturating_add(other.reach[code].cost);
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
