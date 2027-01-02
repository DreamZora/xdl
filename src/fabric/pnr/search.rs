//! Bidirectional shortest paths in (conductor, polarity) space. The reverse
//! index refers to the original directed switches, never to invented edges.
mod frontier;
use super::{index::Switch, minimum_cost, Hop, Incoming, Occupancy};
use crate::fabric::{Edge, Graph, Net, Wire};
use frontier::Frontier;
use std::collections::HashMap;

const FORWARD: usize = 0;
const BACKWARD: usize = 1;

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

// Each direction normally uses one 64-bit record per state instead of two
// independent 64-bit arrays. A live label with distance WIDE indexes the exception
// table by state. The table is private to this front and this search.
const WIDE: u32 = u16::MAX as u32;
const ROUND: u32 = WIDE + 1;
const ORDINAL_BITS: u32 = 8;
const ORDINAL_MASK: u32 = (1 << ORDINAL_BITS) - 1;

#[derive(Clone, Copy, Default)]
struct Record {
    label: u32,
    via: u32,
}

// After a relaxation the bidirectional search checks the opposite label
// for the same state. Keep the two records together without merging them.
#[derive(Clone, Copy, Default)]
#[repr(align(16))]
struct Pair([Record; 2]);

struct Labels {
    records: Vec<Pair>,
    origin: u32,
    wide: [HashMap<usize, (u64, Switch)>; 2],
    queues: [Frontier; 2],
}

impl Labels {
    fn new(wires: usize) -> Self {
        Self {
            records: vec![Pair::default(); 2 * wires],
            origin: 0,
            wide: Default::default(),
            queues: Default::default(),
        }
    }

    #[inline]
    fn cost(&self, side: usize, state: usize) -> u64 {
        let distance = self.origin - self.records[state].0[side].label;
        if distance == WIDE {
            return self.exception(side, state).0;
        }
        if distance < WIDE {
            u64::from(distance)
        } else {
            u64::MAX
        }
    }

    #[inline]
    fn reached(&self, side: usize, state: usize) -> bool {
        // Last round's roots equal the cutoff. A spill in this round
        // uses the label immediately above it.
        self.records[state].0[side].label > self.origin - ROUND
    }

    #[cold]
    fn exception(&self, side: usize, state: usize) -> (u64, Switch) {
        self.wide[side][&state]
    }

    #[cold]
    fn spill(&mut self, side: usize, state: usize, cost: u64, via: Switch) -> Record {
        self.wide[side].insert(state, (cost, via));
        Record {
            label: self.origin - WIDE,
            via: 0,
        }
    }

    fn clear(&mut self) {
        // All earlier labels are now at least ROUND away. Only a
        // current label can have distance WIDE and access the spill table.
        if let Some(origin) = self.origin.checked_add(ROUND) {
            self.origin = origin;
        } else {
            self.records.fill(Pair::default());
            self.origin = ROUND;
        }
        for side in [FORWARD, BACKWARD] {
            self.wide[side].clear();
            self.queues[side].clear();
        }
    }

    #[inline]
    fn record(&mut self, side: usize, state: usize, cost: u64, via: Switch) {
        debug_assert!(cost < self.cost(side, state));
        let (from, index) = via;
        let entry =
            if cost < u64::from(WIDE) && index <= ORDINAL_MASK && from <= Wire::MAX >> ORDINAL_BITS
            {
                Record {
                    label: self.origin - cost as u32,
                    via: (from << ORDINAL_BITS) | index,
                }
            } else {
                self.spill(side, state, cost, via)
            };
        self.records[state].0[side] = entry;
        self.queues[side].push(cost, state);
    }

    fn root(&mut self, side: usize, state: usize) {
        if self.records[state].0[side].label != self.origin {
            self.record(side, state, 0, (0, 0));
        }
    }

    fn follow(&self, graph: &Graph, mut state: usize, side: usize, path: &mut Vec<Hop>) {
        while self.cost(side, state) != 0 {
            let record = self.records[state].0[side];
            let (from, index) = if self.origin - record.label == WIDE {
                self.exception(side, state).1
            } else {
                (record.via >> ORDINAL_BITS, record.via & ORDINAL_MASK)
            };
            let edge = graph.edges[from as usize][index as usize];
            path.push((from, index as usize));
            let previous = if side == BACKWARD { edge.to } else { from };
            state = 2 * previous as usize + ((state & 1) ^ usize::from(edge.invert));
        }
    }
}

pub(super) struct Search<'a> {
    incoming: &'a Incoming<'a>,
    labels: Labels,
    pub(super) queue_pops: usize,
    pub(super) visited_edges: usize,
}

impl<'a> Search<'a> {
    pub(super) fn new(incoming: &'a Incoming<'a>, wires: usize) -> Self {
        Self {
            incoming,
            labels: Labels::new(wires),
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
        let labels = &mut self.labels;
        labels.clear();
        let usage = view.usage();
        // Large trees are already indexed by phase. From the sink, the
        // first settled trunk state is optimal, with no O(fanout) seeding.
        let from_sink = V::SNAPSHOT && trunk.len() >= 32;
        if !from_sink {
            for &wire in trunk {
                let phase = view.phase(wire) == 2;
                labels.root(FORWARD, 2 * wire as usize + usize::from(phase));
            }
        }
        labels.root(BACKWARD, 2 * sink as usize);
        let mut best = u64::MAX;
        let mut meeting = None;
        let graph = usage.graph;
        while let Some(right) = labels.queues[BACKWARD].next_cost() {
            let (reverse, cost) = if from_sink {
                (true, right)
            } else {
                let Some(left) = labels.queues[FORWARD].next_cost() else {
                    break;
                };
                if left + right >= best {
                    break;
                }
                (right < left, right.min(left))
            };
            let side = usize::from(reverse);
            let other = usize::from(!reverse);
            let state = labels.queues[side].pop_at(cost);
            if V::SNAPSHOT {
                self.queue_pops += 1;
            }
            if cost != labels.cost(side, state) {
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
                let prior = labels.cost(side, code);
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
                labels.record(side, code, distance, (from, index as u32));
                if !from_sink && labels.reached(other, code) {
                    let sum = distance.saturating_add(labels.cost(other, code));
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
            labels.follow(graph, state, FORWARD, &mut path);
            path.reverse();
        }
        labels.follow(graph, state, BACKWARD, &mut path);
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
    use super::{Edge, Graph, Labels, Pair, Record, BACKWARD, FORWARD, WIDE};

    #[test]
    fn each_search_forgets_even_a_cheaper_old_label() {
        let mut front = Labels::new(3);
        front.clear();
        front.root(FORWARD, 1);
        front.record(FORWARD, 4, 9, (0, 1));
        front.clear();
        assert_eq!(front.cost(FORWARD, 1), u64::MAX);
        assert_eq!(front.cost(FORWARD, 4), u64::MAX);
        front.record(FORWARD, 4, 2 * u64::from(u32::MAX), (1, 1));
        assert_eq!(front.cost(FORWARD, 4), 2 * u64::from(u32::MAX));
        front.origin = u32::MAX;
        front.record(FORWARD, 2, 11, (0, 2));
        front.clear();
        assert_eq!(front.cost(FORWARD, 2), u64::MAX);
        assert_eq!(front.cost(FORWARD, 4), u64::MAX);
        assert_eq!(front.queues[FORWARD].next_cost(), None);
        front.root(FORWARD, 2);
        assert_eq!(front.cost(FORWARD, 2), 0);
    }

    #[test]
    fn short_and_long_costs_keep_distinct_phases_and_full_predecessors() {
        assert_eq!(std::mem::size_of::<Record>(), 8);
        assert_eq!(std::mem::size_of::<Pair>(), 16);
        let mut front = Labels::new(3);
        let limit = u64::from(WIDE);
        front.clear();
        front.record(FORWARD, 2, limit - 1, (0x00ff_ffff, 255));
        assert_eq!(front.records[2].0[FORWARD].via, u32::MAX);
        assert_eq!(front.cost(FORWARD, 2), limit - 1);
        assert!(front.wide.iter().all(|w| w.is_empty()));
        front.record(FORWARD, 3, limit, (1, 1));
        assert_eq!(front.cost(FORWARD, 3), limit);
        assert_eq!(front.cost(FORWARD, 2), limit - 1);
        front.record(FORWARD, 3, 33, (1, u32::MAX));
        assert_eq!(front.exception(FORWARD, 3), (33, (1, u32::MAX)));
        front.record(FORWARD, 3, 31, (1, 0));
        assert_eq!(front.cost(FORWARD, 3), 31);
        // Both stale entries must still be queued and counted.
        for (cost, state) in [(31, 3), (33, 3), (limit - 1, 2), (limit, 3)] {
            assert_eq!(front.queues[FORWARD].next_cost(), Some(cost));
            assert_eq!(front.queues[FORWARD].pop_at(cost), state);
        }
        front.record(FORWARD, 5, limit + 1, (u32::MAX, 2));
        assert_eq!(front.exception(FORWARD, 5), (limit + 1, (u32::MAX, 2)));
        front.clear();
        assert_eq!(front.cost(FORWARD, 5), u64::MAX);
        assert!(front.wide.iter().all(|w| w.is_empty()));
    }

    #[test]
    fn meeting_at_an_inverted_wire_keeps_both_directions_and_their_spills() {
        let mut labels = Labels::new(3);
        labels.clear();
        labels.root(FORWARD, 0);
        labels.root(BACKWARD, 4);
        let mut path = Vec::new();
        let graph = parallel_edges();
        let wide = u64::from(WIDE);
        labels.record(FORWARD, 3, wide + 5, (0, 256));
        labels.record(BACKWARD, 3, wide, (1, 256));
        for side in [FORWARD, BACKWARD] {
            assert!(labels.reached(side, 3));
            assert!(!labels.reached(side, 2));
            labels.follow(&graph, 3, side, &mut path);
        }
        assert_eq!(path, [(0, 256), (1, 256)]);
        labels.record(FORWARD, 3, 8, (0, 255));
        assert_eq!(labels.cost(FORWARD, 3), 8);
        assert_eq!(labels.cost(BACKWARD, 3), wide);
        path.clear();
        labels.follow(&graph, 3, FORWARD, &mut path);
        labels.follow(&graph, 3, BACKWARD, &mut path);
        assert_eq!(path, [(0, 255), (1, 256)]);

        labels.clear();
        assert!(!labels.reached(FORWARD, 0));
        assert!(!labels.reached(BACKWARD, 4));
        labels.origin = u32::MAX;
        labels.record(FORWARD, 3, 8, (0, 255));
        labels.record(BACKWARD, 3, wide, (1, 256));
        labels.clear();
        for side in [FORWARD, BACKWARD] {
            assert!(!labels.reached(side, 3));
            assert_eq!(labels.cost(side, 3), u64::MAX);
            assert_eq!(labels.queues[side].next_cost(), None);
            assert!(labels.wide[side].is_empty());
        }
    }

    fn parallel_edges() -> Graph {
        let row = |to| {
            let mut edges = vec![
                Edge {
                    to,
                    invert: false,
                    start: 0,
                    count: 0,
                    delay_ps: 1
                };
                258
            ];
            edges[255].invert = true;
            edges[256].invert = true;
            edges
        };
        Graph {
            edges: vec![row(1), row(2), vec![]],
            writes: vec![],
        }
    }

    #[test]
    fn recover_the_exact_parallel_switch_in_both_directions() {
        let graph = parallel_edges();
        let mut front = Labels::new(3);
        for side in [FORWARD, BACKWARD] {
            let reverse = side == BACKWARD;
            let (root, end) = if reverse { (4, 0) } else { (0, 4) };
            let mut via = [(0, 255), (1, 256)];
            if reverse {
                via.reverse();
            }
            front.clear();
            front.root(side, root);
            front.record(side, 3, 9, via[0]);
            front.record(side, end, 2 * u64::from(u32::MAX), via[1]);
            let mut path = Vec::new();
            front.follow(&graph, end, side, &mut path);
            if !reverse {
                path.reverse();
            }
            assert_eq!(path, [(0, 255), (1, 256)]);
        }
    }
}
