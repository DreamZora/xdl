//! Placement followed by negotiated-congestion routing on a data-only graph.
//! Site pins and site settings are hard requirements. Other nets' routes may
//! compete during search, but no contested conductor or setting can be emitted.
mod branch;
mod index;
mod place;
mod search;

use super::{site_writes, Circuit, Device, Edge, Graph, Layout, Net, PinMap, Wire, Write};
pub use branch::{BranchRouter, RouteStats};
pub use index::Incoming;
use search::Search;
use std::cell::OnceCell;
use std::cmp::Reverse;
use std::collections::{BTreeMap, HashSet};
use std::ops::{Index, IndexMut};
use std::sync::Arc;

type Hop = (Wire, usize);

pub(super) fn check_bindings(circuit: &Circuit, pins: &PinMap) -> Result<(), String> {
    let mut bound = HashSet::new();
    let mut driven = HashSet::new();
    for cell in &circuit.cells {
        if matches!(cell.kind.as_str(), "input" | "clock" | "output") {
            let pad = pins
                .get(&cell.name)
                .ok_or_else(|| format!("{}: missing pad", cell.name))?;
            if !bound.insert(pad) {
                return Err(format!("{}: pad {pad} already used", cell.name));
            }
        }
        for net in cell.outputs.values() {
            if !driven.insert(net) {
                return Err(format!("{}: multiple drivers for net {net}", cell.name));
            }
        }
    }
    if bound.len() != pins.len() {
        return Err("pin constraint without a port".into());
    }
    for cell in &circuit.cells {
        for (pin, net) in &cell.inputs {
            if !driven.contains(net) {
                return Err(format!("{}.{pin}: no driver for net {net}", cell.name));
            }
        }
    }
    Ok(())
}

struct Tree {
    net: Net,
    source: Wire,
    sinks: Vec<Wire>,
    route: Vec<Hop>,
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
struct Load {
    terminal: Option<Net>,
    users: u32,
    history: u32,
    // During a single net's search: 0 = unset, 1 = true phase, 2 = inverse.
    branch: u8,
}

// Most wires are only visited while exploring. Point their pages at one
// empty row until a terminal, congestion charge or in-flight path writes
// to it. Speculative workers borrow the same immutable snapshot as before.
const PAGE: usize = 64;

struct WireLoads {
    len: usize,
    pages: Vec<Arc<[Load; PAGE]>>,
}

impl WireLoads {
    fn new(len: usize) -> Self {
        let empty = Arc::new([Load::default(); PAGE]);
        Self {
            len,
            pages: vec![empty; len.div_ceil(PAGE)],
        }
    }

    fn len(&self) -> usize {
        self.len
    }
}

impl Index<usize> for WireLoads {
    type Output = Load;

    fn index(&self, wire: usize) -> &Load {
        assert!(wire < self.len);
        &self.pages[wire / PAGE][wire % PAGE]
    }
}

impl IndexMut<usize> for WireLoads {
    fn index_mut(&mut self, wire: usize) -> &mut Load {
        assert!(wire < self.len);
        &mut Arc::make_mut(&mut self.pages[wire / PAGE])[wire % PAGE]
    }
}

// The write number already includes the polarity. Both polarities may
// be requested during negotiation; a hard binding has at most one.
#[derive(Clone)]
struct Settings(Vec<u64>);

impl Settings {
    fn new(bits: u32) -> Self {
        Self(vec![0; (bits as usize).div_ceil(32)])
    }

    #[inline]
    fn contains(&self, w: Write) -> bool {
        self.0[w as usize / 64] & (1u64 << (w % 64)) != 0
    }

    fn insert(&mut self, w: Write) {
        self.0[w as usize / 64] |= 1u64 << (w % 64);
    }

    fn remove(&mut self, w: Write) {
        self.0[w as usize / 64] &= !(1u64 << (w % 64));
    }

    fn pin(&mut self, w: Write, temporary: &mut Vec<Write>) {
        if !self.contains(w) && !self.contains(w ^ 1) {
            self.insert(w);
            temporary.push(w);
        }
    }
}

struct Occupancy<'a> {
    graph: &'a Graph,
    wires: WireLoads,
    fixed: Settings,
    active: Settings,
    // Count all requests by address and value. Sharing identical settings
    // (for example enabling a clock column) consumes no extra capacity.
    requests: Vec<u32>,
    penalty: u32,
}

impl<'a> Occupancy<'a> {
    fn bind(
        graph: &'a Graph,
        circuit: &Circuit,
        device: &Device,
        sites: &[usize],
    ) -> Result<(Self, Vec<Tree>), String> {
        let mut wires = WireLoads::new(device.wires as usize);
        let mut fixed = Settings::new(device.bits);
        let mut trees = BTreeMap::new();
        for (cell, &index) in circuit.cells.iter().zip(sites) {
            let site = &device.sites[index];
            for w in site_writes(cell, site)? {
                fixed.remove(w ^ 1);
                fixed.insert(w);
            }
            for (pin, &net) in &cell.outputs {
                let source = site.pins[pin];
                wires[source as usize].terminal = Some(net);
                trees.insert(
                    net,
                    Tree {
                        net,
                        source,
                        sinks: Vec::new(),
                        route: Vec::new(),
                    },
                );
            }
        }
        for (cell, &index) in circuit.cells.iter().zip(sites) {
            for (pin, net) in &cell.inputs {
                let wire = device.sites[index].pins[pin];
                wires[wire as usize].terminal = Some(*net);
                trees.get_mut(net).unwrap().sinks.push(wire);
            }
        }
        let mut trees: Vec<_> = trees.into_values().collect();
        trees.sort_by_key(|tree| Reverse(tree.sinks.len()));
        let usage = Self {
            graph,
            wires,
            fixed,
            active: Settings::new(device.bits),
            requests: vec![0; device.bits as usize * 2],
            penalty: 16,
        };
        Ok((usage, trees))
    }

    fn conflicts(&self, edge: Edge) -> bool {
        self.graph
            .settings(edge)
            .iter()
            .any(|&w| self.active.contains(w ^ 1))
    }

    fn step_cost(&self, edge: Edge) -> Option<u32> {
        self.step_cost_with(edge, &self.fixed)
    }

    // A worker's table includes the same site commitments plus that
    // tree's temporary switch settings. Walk the edge writes only once.
    fn step_cost_with(&self, edge: Edge, fixed: &Settings) -> Option<u32> {
        let load = &self.wires[edge.to as usize];
        let mut contested = load.users > 0;
        for &w in self.graph.settings(edge) {
            if fixed.contains(w ^ 1) {
                return None;
            }
            contested |= self.active.contains(w ^ 1);
        }
        Some(minimum_cost(edge) + load.history + if contested { self.penalty } else { 0 })
    }

    fn account(&mut self, route: &[Hop], add: bool) {
        let change = |count: &mut u32| {
            if add {
                *count += 1;
            } else {
                *count -= 1;
            }
        };
        for &(from, index) in route {
            let edge = self.graph.edges[from as usize][index];
            change(&mut self.wires[edge.to as usize].users);
            for &w in self.graph.settings(edge) {
                let count = &mut self.requests[w as usize];
                change(count);
                if *count == 0 {
                    self.active.remove(w);
                } else if add && *count == 1 {
                    self.active.insert(w);
                }
            }
        }
    }

    fn contested(&mut self, tree: &Tree) -> bool {
        let mut reroute = false;
        for &(from, index) in &tree.route {
            let edge = self.graph.edges[from as usize][index];
            if self.wires[edge.to as usize].users > 1 || self.conflicts(edge) {
                self.wires[edge.to as usize].history += 8;
                reroute = true;
            }
        }
        reroute
    }

    fn connect(
        &mut self,
        search: &mut Search<'_>,
        tree: &mut Tree,
        seed: u64,
    ) -> Result<(), String> {
        self.account(&tree.route, false);
        tree.route.clear();
        let mut temporary = Vec::new();
        let mut trunk = vec![tree.source];
        self.wires[tree.source as usize].branch = 1;
        tree.sinks
            .sort_unstable_by_key(|&wire| place::mix(seed ^ u64::from(wire)));
        for &sink in &tree.sinks {
            if self.wires[sink as usize].branch == 1 {
                continue;
            }
            let path = search.branch(self, tree.net, &trunk, sink).ok_or_else(|| {
                format!(
                    "net {}: no compatible path from wire {} to wire {sink} with positive polarity",
                    tree.net, tree.source
                )
            })?;
            for &(from, index) in &path {
                let edge = self.graph.edges[from as usize][index];
                let inverted = self.wires[from as usize].branch == 2;
                self.wires[edge.to as usize].branch = 1 + u8::from(inverted ^ edge.invert);
                trunk.push(edge.to);
                for &w in self.graph.settings(edge) {
                    self.fixed.pin(w, &mut temporary);
                }
            }
            tree.route.extend(path);
        }
        for wire in trunk {
            self.wires[wire as usize].branch = 0;
        }
        for w in temporary {
            self.fixed.remove(w);
        }
        self.account(&tree.route, true);
        Ok(())
    }

    fn route(
        mut self,
        mut trees: Vec<Tree>,
        search: &mut Search<'_>,
        seed: u64,
    ) -> Result<BTreeMap<Net, Vec<Hop>>, String> {
        let mut pending: Vec<_> = (0..trees.len()).collect();
        for round in 0..32 {
            let salt = place::mix(seed ^ round);
            for &index in &pending {
                self.connect(search, &mut trees[index], salt)?;
            }
            pending.clear();
            for (index, tree) in trees.iter().enumerate() {
                if self.contested(tree) {
                    pending.push(index);
                }
            }
            if pending.is_empty() {
                return Ok(trees.into_iter().map(|t| (t.net, t.route)).collect());
            }
            pending.sort_unstable_by_key(|&i| place::mix(salt ^ i as u64));
            self.penalty += 12;
        }
        Err(format!(
            "routing congestion: {} nets still share wires or require conflicting settings (including net {})",
            pending.len(), trees[pending[0]].net
        ))
    }
}

// Delay is a tie breaker for routing, not a timing analysis. Congestion
// charges can only increase this positive lower bound.
fn minimum_cost(edge: Edge) -> u32 {
    8 + (edge.delay_ps / 256).min(3)
}

/// Place and route using an explicit, validated device graph. Routing failure
/// means no legal answer was found in the search budget, not impossibility.
pub fn place_route(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    pins: &PinMap,
    seed: u64,
) -> Result<Layout, String> {
    solve(circuit, device, graph, pins, seed, None)
}

/// Reuse the graph index, not a previous candidate's placement or occupancy.
pub fn place_route_indexed(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    pins: &PinMap,
    seed: u64,
    index: &Incoming<'_>,
) -> Result<Layout, String> {
    index.check_graph(graph)?;
    solve(circuit, device, graph, pins, seed, Some(index))
}

fn solve(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    pins: &PinMap,
    mut seed: u64,
    index: Option<&Incoming<'_>>,
) -> Result<Layout, String> {
    check_bindings(circuit, pins)?;
    if graph.edges.len() != device.wires as usize {
        return Err("routing graph and device wire counts differ".into());
    }
    // The standalone entry point builds its own index only after a
    // successful placement. All attempts share it.
    let local = OnceCell::new();
    let mut search = None;
    let mut failure = String::new();
    for _ in 0..6 {
        let sites = match place::place(circuit, device, graph, pins, seed) {
            Ok(sites) => sites,
            Err(reason) => {
                failure = reason;
                seed = place::mix(seed);
                continue;
            }
        };
        let (usage, trees) = Occupancy::bind(graph, circuit, device, &sites)?;
        let search = search.get_or_insert_with(|| {
            let incoming = index.unwrap_or_else(|| local.get_or_init(|| Incoming::new(graph)));
            Search::new(incoming, graph.edges.len())
        });
        match usage.route(trees, search, seed) {
            Ok(routes) => return Ok(Layout { sites, routes }),
            Err(reason) => failure = reason,
        }
        seed = place::mix(seed);
    }
    Err(failure)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rollback_keeps_other_requests_and_fixed_fields() {
        let edge = |start, count| Edge {
            to: start + 1,
            start,
            count,
            delay_ps: 0,
            invert: false,
        };
        let graph = Graph {
            edges: vec![vec![edge(0, 2), edge(2, 1), edge(3, 2), edge(5, 0)]],
            writes: vec![0, 63, 63, 62, 64],
        };
        let mut usage = Occupancy {
            graph: &graph,
            wires: WireLoads::new(7),
            fixed: Settings::new(67),
            active: Settings::new(67),
            requests: vec![0; 134],
            penalty: 16,
        };
        let routes = &graph.edges[0];
        for (index, add) in [
            (0, true),
            (1, true),
            (0, false),
            (2, true),
            (2, false),
            (1, false),
        ] {
            usage.account(&[(0, index)], add);
            for w in 0..134 {
                assert_eq!(usage.active.contains(w), usage.requests[w as usize] != 0);
            }
            for &candidate in routes {
                let contested = graph
                    .settings(candidate)
                    .iter()
                    .any(|w| usage.requests[(w ^ 1) as usize] != 0);
                let cost = if contested || usage.wires[candidate.to as usize].users != 0 {
                    24
                } else {
                    8
                };
                assert_eq!(usage.step_cost(candidate), Some(cost));
            }
        }
        usage.account(&[(0, 1)], true);
        let shared = routes[2];
        assert_eq!(usage.step_cost(shared), Some(24));
        usage.fixed.insert(128);
        let mut worker = usage.fixed.clone();
        let mut touched = vec![];
        for w in [65, 65, 127, 128, 133] {
            worker.pin(w, &mut touched);
        }
        assert_eq!(touched, [65, 127, 133]);
        // The first write is only contested; the second is forbidden.
        assert_eq!(usage.step_cost_with(shared, &worker), None);
        assert_eq!(usage.step_cost(shared), Some(24));
        for w in touched {
            worker.remove(w);
        }
        assert_eq!(worker.0, usage.fixed.0);
        assert_eq!(usage.step_cost_with(shared, &worker), Some(24));
        usage.account(&[(0, 1)], false);
        assert_eq!(usage.step_cost_with(shared, &worker), Some(8));
    }

    #[test]
    fn only_writes_separate_conductor_pages() {
        let mut loads = WireLoads::new(8 * PAGE + 1);
        let mut expected = vec![Load::default(); loads.len()];
        let check = |loads: &WireLoads, rows: &[Load]| {
            for (i, row) in rows.iter().enumerate() {
                assert_eq!(loads[i], *row, "wire {i}");
            }
        };
        check(&loads, &expected);
        let empty = &loads.pages[2];
        assert!(loads.pages.iter().all(|p| Arc::ptr_eq(p, empty)));

        loads[63].terminal = Some(Net::MAX);
        loads[64].terminal = Some(0);
        loads[63].branch = 2;
        loads[512].users = 3;
        loads[63].branch = 0;
        expected[63].terminal = Some(Net::MAX);
        expected[64].terminal = Some(0);
        expected[512].users = 3;
        check(&loads, &expected);
        let empty = &loads.pages[2];
        for (i, p) in loads.pages.iter().enumerate() {
            assert_eq!(Arc::ptr_eq(p, empty), (2..8).contains(&i));
        }
        let original = Arc::as_ptr(&loads.pages[0]);
        for (i, row) in expected.iter_mut().enumerate() {
            row.history = (i as u32) * 8;
            row.branch = (i % 3) as u8;
            loads[i].history = row.history;
            loads[i].branch = row.branch;
        }
        assert_eq!(Arc::as_ptr(&loads.pages[0]), original);
        check(&loads, &expected);
    }
}
