//! Bidirectional shortest paths in (conductor, polarity) space. The reverse
//! index refers to the original directed switches, never to invented edges.
use super::{index::Switch, Hop, Incoming, Occupancy};
use crate::fabric::{Edge, Graph, Net, Wire};
use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};

// The legacy router edits temporary marks in place. Snapshot workers keep
// them private, so a thread cannot see a sibling's uncommitted branch.
pub(super) trait TreeView {
    const SNAPSHOT: bool;
    fn usage(&self) -> &Occupancy<'_>;
    fn phase(&self, wire: Wire) -> u8;
    fn cost(&self, edge: Edge) -> Option<u32>;
}

impl TreeView for Occupancy<'_> {
    const SNAPSHOT: bool = false;

    fn usage(&self) -> &Occupancy<'_> {
        self
    }

    fn phase(&self, wire: Wire) -> u8 {
        self.wires[wire as usize].branch
    }

    fn cost(&self, edge: Edge) -> Option<u32> {
        self.step_cost(edge)
    }
}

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
    pub(super) queue_pops: usize,
    pub(super) visited_edges: usize,
}

impl<'a> Search<'a> {
    pub(super) fn new(incoming: &'a Incoming<'a>, wires: usize) -> Self {
        Self {
            incoming,
            forward: Front::new(wires),
            backward: Front::new(wires),
            queue_pops: 0,
            visited_edges: 0,
        }
    }

    fn shortest<V: TreeView>(
        &mut self,
        view: &V,
        net: Net,
        trunk: &[Wire],
        sink: Wire,
        blocked: &[Hop],
    ) -> Option<Vec<Hop>> {
        self.forward.clear();
        self.backward.clear();
        let usage = view.usage();
        // Large trees are already indexed by phase. From the sink, the
        // first settled trunk state is optimal, with no O(fanout) seeding.
        let from_sink = V::SNAPSHOT && trunk.len() >= 32;
        if !from_sink {
            for &wire in trunk {
                let phase = view.phase(wire) == 2;
                self.forward
                    .relax(2 * wire as usize + usize::from(phase), 0, (0, 0));
            }
        }
        self.backward.relax(2 * sink as usize, 0, (0, 0));
        let mut best = u64::MAX;
        let mut meeting = None;
        let graph = usage.graph;
        while let Some(&Reverse((right, _))) = self.backward.queue.peek() {
            let reverse = if from_sink {
                true
            } else {
                let Some(&Reverse((left, _))) = self.forward.queue.peek() else {
                    break;
                };
                if left + right >= best {
                    break;
                }
                right < left
            };
            let (front, other) = if reverse {
                (&mut self.backward, &self.forward)
            } else {
                (&mut self.forward, &self.backward)
            };
            let Reverse((cost, state)) = front.queue.pop().unwrap();
            if V::SNAPSHOT {
                self.queue_pops += 1;
            }
            if cost != front.cost(state) {
                continue;
            }
            let wire = (state / 2) as Wire;
            if from_sink && view.phase(wire) != 0 {
                meeting = Some(state);
                break;
            }
            let mut visit = |from: Wire, index: usize| {
                if V::SNAPSHOT {
                    self.visited_edges += 1;
                }
                let edge = graph.edges[from as usize][index];
                let next = if reverse { from } else { edge.to };
                let phase = ((state & 1) != 0) ^ edge.invert;
                let load = &usage.wires[next as usize];
                let branch = view.phase(next);
                if load.terminal.is_some_and(|owner| owner != net || phase)
                    || (branch != 0 && (!reverse || phase != (branch == 2)))
                    || blocked.contains(&(from, index))
                {
                    return;
                }
                let Some(step) = view.cost(edge) else {
                    return;
                };
                let code = 2 * next as usize + usize::from(phase);
                let distance = cost + u64::from(step);
                if front.relax(code, distance, (from, index as u32)) && !from_sink {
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
        if !from_sink {
            self.forward.follow(graph, state, false, &mut path);
            path.reverse();
        }
        self.backward.follow(graph, state, true, &mut path);
        Some(path)
    }

    pub(super) fn branch<V: TreeView>(
        &mut self,
        view: &V,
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
            if let Some(path) = self.shortest(view, net, trunk, sink, &blocked) {
                let Some((a, b)) = conflict(view.usage().graph, &path) else {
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
