//! Grow a tree backwards from each still-unconnected sink to the existing
//! tree. A fixed sink order gives one construction per irredundant tree. The
//! stack holds only cursors and undo marks, not a graph copy per branch.
mod support;

use super::{claims::Demand, Hop, Layout, Net, Problem, SearchReport, Signal, Trials, Wire};
use crate::fabric::{site_writes, Write};
use std::collections::{BTreeMap, HashMap};

const MAX_TRIALS: usize = 250_000;
pub(super) const MAX_GRAPH: usize = 65_536;
const MAX_WITNESSES: usize = 4096;
// Also cap the aggregate size of retained sites, route maps and switches.
const MAX_LAYOUT_UNITS: usize = 4_194_304;

#[derive(Clone, Copy)]
enum Step {
    Site(usize),
    Edge {
        sink: usize,
        wire: Wire,
        negative: bool,
    },
    Done,
}

struct Frame {
    step: Step,
    next: usize,
    mark: usize,
}

// Only the first acquisition is logged. Later identical requests are nested
// inside it and cannot outlive it when we roll back a suffix of the search.
enum Undo<'a> {
    Resource(u32),
    Setting(u32),
    Capacity(&'a Demand),
    Terminal(Wire),
    Island(Net),
    Root(Wire),
    Edge(Net, Wire),
}

// Disconnectivity is a sound lower bound even with selectable, shared or
// inverting edges. Never use the converse to infer a legal route.
fn islands(problem: &Problem<'_>) -> Vec<Wire> {
    let rows = &problem.graph.edges;
    let mut labels = vec![Wire::MAX; rows.len()];
    let mut stack = Vec::new();
    for root in 0..rows.len() {
        if labels[root] != Wire::MAX {
            continue;
        }
        let label = root as Wire;
        labels[root] = label;
        stack.push(label);
        while let Some(wire) = stack.pop() {
            let successors = rows[wire as usize].iter().map(|e| e.to);
            let predecessors = problem.index.at(wire).iter().map(|&(from, _)| from);
            for next in successors.chain(predecessors) {
                let entry = &mut labels[next as usize];
                if *entry == Wire::MAX {
                    *entry = label;
                    stack.push(next);
                }
            }
        }
    }
    labels
}

struct Search<'a> {
    problem: &'a Problem<'a>,
    choices: Vec<(usize, Vec<usize>)>,
    sinks: Vec<(Net, usize, &'a str)>,
    layout: Layout,
    trail: Vec<Undo<'a>>,
    resources: HashMap<u32, &'a str>,
    bits: HashMap<u32, (bool, &'a str)>,
    used: BTreeMap<&'a str, u64>,
    shared: BTreeMap<&'a str, Signal>,
    terminals: HashMap<Wire, Net>,
    island: Vec<Wire>,
    anchored: HashMap<Net, Wire>,
    // A root has depth 0. A wire added for sink i has depth i+1. Meeting an
    // earlier depth reuses a trunk; meeting the same depth creates a cycle.
    wires: HashMap<Wire, (Signal, usize)>,
}

impl<'a> Search<'a> {
    fn new(problem: &'a Problem<'a>, work: &Trials) -> Self {
        let mut choices = Vec::new();
        let mut sinks = Vec::new();
        let mut routes = BTreeMap::new();
        for (id, cell) in problem.circuit.cells.iter().enumerate() {
            let pad = problem.pins.get(&cell.name);
            let mut sites = Vec::new();
            for (index, site) in problem.device.sites.iter().enumerate() {
                if site.kind == cell.kind
                    && site.pad.as_ref() == pad
                    && site.params.len() == cell.params.len()
                {
                    // Only reorder within identical kind, geometry of the
                    // parameter vector and named terminal map. All peers
                    // pass the same compatibility test above.
                    sites.push(work.sites.get(&index).map_or(index, |s| s.at_position));
                }
            }
            choices.push((id, sites));
            for &net in cell.outputs.values() {
                routes.insert(net, Vec::new());
            }
            for (pin, &net) in &cell.inputs {
                sinks.push((net, id, pin.as_str()));
            }
        }
        choices.sort_by_key(|(_, sites)| sites.len());
        sinks.sort_by_key(|&(net, _, _)| net);
        Self {
            problem,
            layout: Layout {
                sites: vec![0; choices.len()],
                routes,
            },
            choices,
            sinks,
            trail: Vec::new(),
            resources: HashMap::new(),
            bits: HashMap::new(),
            used: BTreeMap::new(),
            shared: BTreeMap::new(),
            terminals: HashMap::new(),
            island: islands(problem),
            anchored: HashMap::new(),
            wires: HashMap::new(),
        }
    }

    fn rollback(&mut self, mark: usize) {
        while self.trail.len() > mark {
            match self.trail.pop().unwrap() {
                Undo::Resource(id) => {
                    self.resources.remove(&id);
                }
                Undo::Setting(addr) => {
                    self.bits.remove(&addr);
                }
                Undo::Capacity(item) => {
                    for (pool, amount) in &item.claims {
                        *self.used.get_mut(pool.as_str()).unwrap() -= amount;
                    }
                    if let Some(key) = &item.share {
                        self.shared.remove(key.as_str());
                    }
                }
                Undo::Terminal(wire) => {
                    self.terminals.remove(&wire);
                }
                Undo::Island(net) => {
                    self.anchored.remove(&net);
                }
                Undo::Root(wire) => {
                    self.wires.remove(&wire);
                }
                Undo::Edge(net, wire) => {
                    self.wires.remove(&wire);
                    self.layout.routes.get_mut(&net).unwrap().pop();
                }
            }
        }
    }

    fn claim(&mut self, item: &'a Demand, signal: Option<Signal>) -> Result<(), String> {
        if let (Some(key), Some(signal)) = (&item.share, signal) {
            if let Some(&owner) = self.shared.get(key.as_str()) {
                return if signal == owner {
                    Ok(())
                } else {
                    Err(format!(
                        "{}: share {key} has incompatible drivers or polarity",
                        item.name
                    ))
                };
            }
        }
        // A multi-pool request is indivisible even when a late pool is full.
        for (pool, &amount) in &item.claims {
            let capacity = self.problem.rules.pools[pool];
            let used = self.used.get(pool.as_str()).copied().unwrap_or(0);
            if amount > capacity - used {
                return Err(format!(
                    "{}: pool {pool} capacity {capacity}, used {used}, requested {amount}",
                    item.name
                ));
            }
        }
        for (pool, amount) in &item.claims {
            *self.used.entry(pool).or_default() += amount;
        }
        if let (Some(key), Some(signal)) = (&item.share, signal) {
            self.shared.insert(key, signal);
        }
        self.trail.push(Undo::Capacity(item));
        Ok(())
    }

    fn write(&mut self, name: &'a str, settings: &[Write]) -> Result<(), String> {
        for &write in settings {
            let address = write >> 1;
            let value = write & 1 != 0;
            if let Some(&(prior, owner)) = self.bits.get(&address) {
                if prior != value {
                    return Err(format!(
                        "{name} conflicts with {owner} at configuration bit {address}"
                    ));
                }
            } else {
                self.bits.insert(address, (value, name));
                self.trail.push(Undo::Setting(address));
            }
        }
        Ok(())
    }

    fn place(&mut self, rank: usize, choice: usize) -> Result<Step, String> {
        let (id, sites) = &self.choices[rank];
        let id = *id;
        let slot = sites[choice];
        let cell = &self.problem.circuit.cells[id];
        let site = &self.problem.device.sites[slot];
        for &resource in &site.resources {
            if let Some(owner) = self.resources.get(&resource) {
                return Err(format!(
                    "{}: resource {resource} occupied by {owner}",
                    site.name
                ));
            }
            self.resources.insert(resource, &site.name);
            self.trail.push(Undo::Resource(resource));
        }
        self.write(&site.name, &site_writes(cell, site)?)?;
        if let Some(item) = self.problem.rules.sites.get(slot) {
            self.claim(item, item.site_signal(cell)?)?;
        }
        for (pin, &net) in cell.inputs.iter().chain(&cell.outputs) {
            let &wire = site
                .pins
                .get(pin)
                .ok_or_else(|| format!("{}: missing pin {pin}", site.name))?;
            let island = *self
                .island
                .get(wire as usize)
                .ok_or_else(|| format!("{}: pin {pin} outside the routing graph", site.name))?;
            if let Some(&first) = self.anchored.get(&net) {
                if island != self.island[first as usize] {
                    return Err(format!(
                        "net {net}: no path between wire {first} and {}.{pin} on wire {wire}",
                        site.name
                    ));
                }
            } else {
                self.anchored.insert(net, wire);
                self.trail.push(Undo::Island(net));
            }
            if let Some(&owner) = self.terminals.get(&wire) {
                if net != owner {
                    return Err(format!(
                        "{}: nets {owner} and {net} contend for wire {wire}",
                        site.name
                    ));
                }
            } else {
                self.terminals.insert(wire, net);
                self.trail.push(Undo::Terminal(wire));
            }
        }
        for (pin, &net) in &cell.outputs {
            let wire = site.pins[pin];
            self.wires.insert(wire, ((net, false), 0));
            self.trail.push(Undo::Root(wire));
        }
        self.layout.sites[id] = slot;
        Ok(if rank + 1 < self.choices.len() {
            Step::Site(rank + 1)
        } else {
            self.next_sink(0)
        })
    }

    fn next_sink(&self, start: usize) -> Step {
        for (sink, &(_, cell, pin)) in self.sinks.iter().enumerate().skip(start) {
            let wire = self.problem.device.sites[self.layout.sites[cell]].pins[pin];
            if !self.wires.contains_key(&wire) {
                return Step::Edge {
                    sink,
                    wire,
                    negative: false,
                };
            }
        }
        Step::Done
    }

    fn route(
        &mut self,
        sink: usize,
        wire: Wire,
        negative: bool,
        choice: usize,
        order: &super::order::Order,
    ) -> Result<Step, String> {
        let net = self.sinks[sink].0;
        let row = self.problem.index.at(wire);
        let (from, ordinal) = order
            .get(&wire)
            .map_or_else(|| row[row.len() - choice - 1], |sorted| sorted[choice]);
        let hop: Hop = (from, ordinal as usize);
        if let Some(name) = self.problem.index.disabled_switch(from, hop.1) {
            return Err(format!("disabled_switches: switch {name:?} is unavailable"));
        }
        let edge = self.problem.graph.edges[from as usize][hop.1];
        let phase = negative ^ edge.invert;
        if let Some(&owner) = self.terminals.get(&from) {
            if owner != net || phase {
                return Err(format!(
                    "net {net}: incompatible driver or polarity at terminal {from}"
                ));
            }
        }
        let joined = if let Some(&(signal, depth)) = self.wires.get(&from) {
            if signal != (net, phase) || depth == sink + 1 {
                return Err(format!("net {net}: wire {from} already driven or cyclic"));
            }
            true
        } else {
            false
        };
        let item = self.problem.rules.switches.get(&hop);
        if let Some(item) = item {
            self.claim(item, Some((net, negative)))?;
        }
        let name = item.map_or("switch", |item| item.name.as_str());
        self.write(name, self.problem.graph.settings(edge))?;
        self.wires.insert(wire, ((net, negative), sink + 1));
        self.layout.routes.get_mut(&net).unwrap().push(hop);
        self.trail.push(Undo::Edge(net, wire));
        Ok(if joined {
            self.next_sink(sink + 1)
        } else {
            Step::Edge {
                sink,
                wire: from,
                negative: phase,
            }
        })
    }
}

pub(super) fn enumerate(problem: &Problem<'_>, work: &mut Trials) -> SearchReport {
    let mut result = SearchReport::default();
    let mut search = Search::new(problem, work);
    let first = if search.choices.is_empty() {
        Step::Done
    } else {
        Step::Site(0)
    };
    let mut stack = vec![Frame {
        step: first,
        next: 0,
        mark: 0,
    }];
    let mut trials = 0;
    let mut units = 0;
    // For sparse graphs with a large configuration, cap the additional
    // packed value and assignment maps, even for rejected complete trees.
    let mut repair_bytes = 64 * 1024 * 1024usize;
    let mut filtered = false;
    while !stack.is_empty() {
        // Preserve the ordinary search prefix and its first diagnostic.
        // Only spend graph work when the initial trials found no layout.
        if !filtered && trials >= 4096 && result.layouts.is_empty() {
            support::prune(&mut search, &mut stack);
            filtered = true;
        }
        let frame = stack.last_mut().unwrap();
        search.rollback(frame.mark);
        let options = match frame.step {
            Step::Site(rank) => search.choices[rank].1.len(),
            Step::Edge { wire, .. } => problem.index.at(wire).len(),
            Step::Done => {
                if problem.device.bits > super::SAMPLE_BITS {
                    let bits = problem.device.bits as usize;
                    let bytes = bits.div_ceil(8) + bits.div_ceil(64) * 8;
                    let Some(left) = repair_bytes.checked_sub(bytes) else {
                        result.reject(
                            "joint search budget exhausted during configuration rechecks".into(),
                        );
                        return result;
                    };
                    repair_bytes = left;
                }
                match problem.check(&search.layout) {
                    Ok(()) => {
                        units += search.layout.sites.len()
                            + search.layout.routes.len() * 16
                            + search.wires.len() * 2;
                        result.layouts.push(search.layout.clone());
                    }
                    Err(reason) => result.reject(reason),
                }
                stack.pop();
                continue;
            }
        };
        if frame.next == options {
            if options == 0 {
                match frame.step {
                    Step::Site(rank) => {
                        let cell = &problem.circuit.cells[search.choices[rank].0];
                        result.reject(format!("{}: no compatible {} site", cell.name, cell.kind));
                    }
                    Step::Edge { sink, wire, .. } => {
                        result.reject(format!(
                            "net {}: no path to wire {wire}",
                            search.sinks[sink].0
                        ));
                    }
                    Step::Done => unreachable!(),
                }
            }
            stack.pop();
            continue;
        }
        if trials >= MAX_TRIALS
            || result.layouts.len() >= MAX_WITNESSES
            || units >= MAX_LAYOUT_UNITS
        {
            result.reject(format!(
                "joint search budget exhausted after {trials} choices"
            ));
            return result;
        }
        trials += 1;
        let choice = frame.next;
        frame.next += 1;
        let next = match frame.step {
            Step::Site(rank) => {
                work.site += 1;
                search.place(rank, choice)
            }
            Step::Edge {
                sink,
                wire,
                negative,
            } => {
                work.edge += 1;
                search.route(sink, wire, negative, choice, &work.order)
            }
            Step::Done => unreachable!(),
        };
        match next {
            Ok(step) => stack.push(Frame {
                step,
                next: 0,
                mark: search.trail.len(),
            }),
            Err(reason) => result.reject(reason),
        }
    }
    result.exhaustive = true;
    result
}
