//! Bidirectional shortest paths in (conductor, polarity) space. The reverse
//! index refers to the original directed switches, never to invented edges.
mod frontier;
use super::{index::Switch, minimum_cost, Hop, Incoming, Occupancy};
use crate::fabric::{Edge, Graph, Net, Wire};
use frontier::Frontier;
use std::collections::HashMap;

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
    // Each search uses a fresh interval of distances. Larger labels mean
    // shorter paths; old intervals and zero-filled pages are always worse.
    labels: Vec<u64>,
    origin: u64,
    stride: u64,
    via: Vec<Switch>,
    queue: Frontier,
}

impl Front {
    fn new(wires: usize) -> Self {
        let states = 2 * wires;
        // A strictly improving walk never revisits a state. Include one
        // more step for the attempted relaxation of its last outgoing edge.
        let stride = (states as u64).saturating_mul(u64::from(u32::MAX));
        Self {
            labels: vec![0; states],
            origin: 0,
            stride,
            via: vec![(0, 0); states],
            queue: Frontier::default(),
        }
    }

    fn cost(&self, state: usize) -> u64 {
        let distance = self.origin - self.labels[state];
        if distance < self.stride {
            distance
        } else {
            u64::MAX
        }
    }

    fn clear(&mut self) {
        if let Some(origin) = self.origin.checked_add(self.stride) {
            self.origin = origin;
        } else {
            self.labels.fill(0);
            self.origin = self.stride;
        }
        self.queue.clear();
    }

    fn record(&mut self, state: usize, cost: u64, via: Switch) {
        debug_assert!(cost < self.stride && cost < self.cost(state));
        self.labels[state] = self.origin - cost;
        self.via[state] = via;
        self.queue.push(cost, state);
    }

    fn root(&mut self, state: usize) {
        if self.labels[state] != self.origin {
            self.record(state, 0, (0, 0));
        }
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
                self.forward.root(2 * wire as usize + usize::from(phase));
            }
        }
        self.backward.root(2 * sink as usize);
        let mut best = u64::MAX;
        let mut meeting = None;
        let graph = usage.graph;
        while let Some(right) = self.backward.queue.next_cost() {
            let (reverse, cost) = if from_sink {
                (true, right)
            } else {
                let Some(left) = self.forward.queue.next_cost() else {
                    break;
                };
                if left + right >= best {
                    break;
                }
                (right < left, right.min(left))
            };
            let (front, other) = if reverse {
                (&mut self.backward, &self.forward)
            } else {
                (&mut self.forward, &self.backward)
            };
            let state = front.queue.pop_at(cost);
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
                // A tie keeps the earlier predecessor. If the base charge
                // alone cannot improve this label, no selector, history or
                // occupancy lookup can make the edge win.
                let code = 2 * next as usize + usize::from(phase);
                let prior = front.origin - front.labels[code];
                if cost + u64::from(minimum_cost(edge)) >= prior {
                    return;
                }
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
                let distance = cost + u64::from(step);
                if distance >= prior {
                    return;
                }
                front.record(code, distance, (from, index as u32));
                if !from_sink {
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

#[cfg(test)]
mod tests {
    use super::Front;
    #[test]
    fn each_search_forgets_even_a_cheaper_old_label() {
        let mut front = Front::new(3);
        front.clear();
        front.root(1);
        front.record(4, 9, (0, 1));
        front.clear();
        assert_eq!(front.cost(1), u64::MAX);
        assert_eq!(front.cost(4), u64::MAX);
        front.record(4, 2 * u64::from(u32::MAX), (1, 1));
        front.origin = u64::MAX;
        front.record(2, 11, (0, 2));
        front.clear();
        assert_eq!(front.cost(2), u64::MAX);
        assert_eq!(front.cost(4), u64::MAX);
        assert_eq!(front.queue.next_cost(), None);
        front.root(2);
        assert_eq!(front.cost(2), 0);
    }
}
