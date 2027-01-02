//! Anchor constrained sites first. Relax the remaining cells toward connected
//! logic, then legalize in order of scarcity, spreading local input demand.
mod spatial;
#[cfg(test)]
mod tests;

use self::spatial::Candidates;
use crate::fabric::{site_writes, Cell, Circuit, Device, Graph, Net, PinMap, Site, Wire, Write};
use std::cmp::Reverse;
use std::collections::{BTreeMap, HashMap, HashSet};

// SplitMix64: deterministic across processes, including seed zero.
pub(super) fn mix(seed: u64) -> u64 {
    let mut z = seed.wrapping_add(0x9e3779b97f4a7c15);
    z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
    z ^ (z >> 31)
}

type Point = (f64, f64);

fn position(site: &Site) -> Point {
    (f64::from(site.x), f64::from(site.y))
}

// A driver/load star is linear in the number of pins. Downweight broadcast
// controls so a reset cannot drag the entire design to one edge of the die.
fn neighbors(circuit: &Circuit) -> Vec<Vec<(usize, f64)>> {
    let mut sources = BTreeMap::new();
    let mut fanout = BTreeMap::<Net, usize>::new();
    for (i, cell) in circuit.cells.iter().enumerate() {
        if cell.kind != "clock" {
            for &net in cell.outputs.values() {
                sources.insert(net, i);
            }
        }
        for &net in cell.inputs.values() {
            *fanout.entry(net).or_default() += 1;
        }
    }
    let mut links = vec![Vec::new(); circuit.cells.len()];
    for (i, cell) in circuit.cells.iter().enumerate() {
        for &net in cell.inputs.values() {
            if let Some(&driver) = sources.get(&net) {
                let weight = 1.0 / fanout[&net] as f64;
                links[i].push((driver, weight));
                links[driver].push((i, weight));
            }
        }
    }
    links
}

fn relax(points: &mut [Point], links: &[Vec<(usize, f64)>], cells: &[usize]) {
    for _ in 0..12 {
        for &i in cells {
            // A small amount of inertia also handles isolated cells.
            let (mut x, mut y) = points[i];
            let mut weight = 1.0;
            for &(neighbor, w) in &links[i] {
                x += points[neighbor].0 * w;
                y += points[neighbor].1 * w;
                weight += w;
            }
            points[i] = (x / weight, y / weight);
        }
    }
}

// Dedicated clock networks can span only a subset of possible storage sites.
// Preserve both polarities during discovery, retaining only true-phase sinks.
fn reachable(graph: &Graph, source: Wire, index: Option<&super::Incoming<'_>>) -> Vec<bool> {
    let mut seen = vec![0u8; graph.edges.len()];
    let mut stack = vec![(source, false)];
    seen[source as usize] = 1;
    while let Some((wire, inverted)) = stack.pop() {
        for (i, edge) in graph.edges[wire as usize].iter().enumerate() {
            if index.is_some_and(|idx| idx.disabled.contains_key(&(wire, i))) {
                continue;
            }
            let phase = inverted ^ edge.invert;
            let flag = 1 << u8::from(phase);
            let dest = &mut seen[edge.to as usize];
            if *dest & flag == 0 {
                *dest |= flag;
                stack.push((edge.to, phase));
            }
        }
    }
    seen.into_iter().map(|mask| mask & 1 != 0).collect()
}

#[derive(Default)]
struct Occupied {
    resources: HashSet<u32>,
    settings: HashSet<Write>,
    conductors: HashMap<Wire, Net>,
    clocks: HashMap<Net, Vec<bool>>,
    pressure: HashMap<(i32, i32), usize>,
    // Candidate roots unable to drive the current cell's bound loads.
    blocked: HashSet<Wire>,
}

impl Occupied {
    // Physical distance can favor the wrong island for every source.
    // Reject only impossible roots, using the same two-phase walk as clocks.
    fn restrict_roots(
        &mut self,
        net: Net,
        candidates: &Candidates,
        device: &Device,
        graph: &Graph,
        index: &super::Incoming<'_>,
        budget: &mut usize,
    ) {
        let Some(left) = budget.checked_sub(self.conductors.len()) else {
            return;
        };
        *budget = left;
        let loads: Vec<_> = self
            .conductors
            .iter()
            .filter_map(|(&wire, &owner)| (owner == net).then_some(wire))
            .collect();
        if loads.is_empty() {
            return;
        }
        let cost = graph.edges.len() + index.len() + 1;
        for &slot in &candidates.indices {
            let Some(left) = budget.checked_sub(cost) else {
                break;
            };
            *budget = left;
            let Some(&root) = device.sites[slot].pins.get("O") else {
                continue;
            };
            let seen = reachable(graph, root, Some(index));
            if loads.iter().any(|&wire| !seen[wire as usize]) {
                self.blocked.insert(root);
            }
        }
    }

    fn compatible(&self, cell: &Cell, site: &Site) -> Option<Vec<Write>> {
        if site
            .resources
            .iter()
            .enumerate()
            .any(|(i, id)| self.resources.contains(id) || site.resources[..i].contains(id))
        {
            return None;
        }
        let mut pins = HashMap::new();
        for (pin, &net) in cell.inputs.iter().chain(&cell.outputs) {
            let &wire = site.pins.get(pin)?;
            if self.blocked.contains(&wire)
                || self
                    .conductors
                    .get(&wire)
                    .is_some_and(|&other| other != net)
                || pins.insert(wire, net).is_some_and(|other| other != net)
                || self
                    .clocks
                    .get(&net)
                    .is_some_and(|mask| !mask[wire as usize])
            {
                return None;
            }
        }
        let mut writes = site_writes(cell, site).ok()?;
        writes.sort_unstable();
        if writes.windows(2).any(|w| w[0] ^ w[1] == 1)
            || writes.iter().any(|w| self.settings.contains(&(w ^ 1)))
        {
            return None;
        }
        Some(writes)
    }

    fn bind(
        &mut self,
        graph: &Graph,
        cell: &Cell,
        site: &Site,
        writes: Vec<Write>,
        index: Option<&super::Incoming<'_>>,
    ) {
        self.resources.extend(&site.resources);
        self.settings.extend(writes);
        for (pin, &net) in cell.inputs.iter().chain(&cell.outputs) {
            let wire = site.pins[pin];
            self.conductors.insert(wire, net);
            if cell.kind == "clock" {
                self.clocks.insert(net, reachable(graph, wire, index));
            }
        }
        // Demand on local routing grows with the number of incoming pins,
        // not just the count of logic slots already used in this tile.
        *self.pressure.entry((site.x, site.y)).or_default() += 1 + cell.inputs.len();
    }

    fn choose(
        &self,
        cell: &Cell,
        device: &Device,
        candidates: &Candidates,
        goal: Point,
        seed: u64,
    ) -> Result<(usize, Vec<Write>), String> {
        let mut best = None;
        let mut limit = (f64::INFINITY, usize::MAX);
        candidates.visit(&device.sites, goal, |indices, distance| {
            let tile = &device.sites[indices[0]];
            let load = self.pressure.get(&(tile.x, tile.y)).copied().unwrap_or(0);
            let base = distance + load as f64 / 3.0;
            #[cfg(test)]
            tests::count(|work| work.evaluated += indices.len());
            for &index in indices {
                let jitter = (mix(seed ^ index as u64) >> 48) as f64 / 32768.0;
                let score = (base + jitter, index);
                if score >= limit {
                    continue;
                }
                #[cfg(test)]
                tests::count(|work| work.checks += 1);
                if let Some(writes) = self.compatible(cell, &device.sites[index]) {
                    best = Some((index, writes));
                    limit = score;
                }
            }
            limit.0
        });
        #[cfg(test)]
        tests::compare(self, cell, device, candidates, goal, seed, &best);
        best.ok_or_else(|| {
            format!(
                "{}: no available {} site with compatible pins, clocks, resources and settings",
                cell.name, cell.kind
            )
        })
    }
}

pub(super) fn place(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    pins: &PinMap,
    seed: u64,
    incoming: Option<&super::Incoming<'_>>,
) -> Result<Vec<usize>, String> {
    #[cfg(test)]
    tests::count(|work| work.attempts += 1);
    let mut groups = BTreeMap::<_, Candidates>::new();
    let mut center = (0.0, 0.0);
    for (i, site) in device.sites.iter().enumerate() {
        groups
            .entry((&site.kind, site.pad.as_ref()))
            .or_default()
            .indices
            .push(i);
        center.0 += f64::from(site.x);
        center.1 += f64::from(site.y);
    }
    let count = device.sites.len().max(1) as f64;
    let center = (center.0 / count, center.1 / count);
    let mut points = vec![center; circuit.cells.len()];
    let mut sites = vec![0; circuit.cells.len()];
    let mut choices = Vec::with_capacity(circuit.cells.len());
    let mut ports = Vec::new();
    let mut movable = Vec::new();
    for (i, cell) in circuit.cells.iter().enumerate() {
        let pad = if matches!(cell.kind.as_str(), "input" | "output" | "clock") {
            ports.push(i);
            Some(
                pins.get(&cell.name)
                    .ok_or_else(|| format!("{}: missing pad", cell.name))?,
            )
        } else {
            movable.push(i);
            None
        };
        let key = (&cell.kind, pad);
        let slots = groups.get_mut(&key).ok_or_else(|| {
            let detail = pad.map(|p| format!(" on pad {p}")).unwrap_or_default();
            format!("{}: no {} site{detail}", cell.name, cell.kind)
        })?;
        slots.demand += 1;
        choices.push(key);
    }
    for group in groups.values_mut() {
        group.prepare(&device.sites);
    }
    let choices: Vec<_> = choices.into_iter().map(|key| &groups[&key]).collect();

    // Resolve all clocks before any consumer. Recompute targets after fixing
    // large macros so surrounding logic clusters around their legal positions.
    ports.sort_by_key(|&i| circuit.cells[i].kind != "clock");
    let degree = |i: usize| circuit.cells[i].inputs.len() + circuit.cells[i].outputs.len();
    let ordinary = |i| degree(i) <= device.lut_inputs.saturating_add(1);
    movable.sort_by_key(|&i| {
        (
            ordinary(i),
            choices[i].indices.len(),
            Reverse(degree(i)),
            mix(seed ^ i as u64),
        )
    });
    let links = neighbors(circuit);
    let mut occupied = Occupied::default();
    let fixed = ports.len();
    let mut order = ports;
    order.extend(movable);
    let mut previous_group = None;
    let mut reach_budget = 1usize << 20;
    for (step, &i) in order.iter().enumerate() {
        if step >= fixed {
            // Once a scarce macro has snapped to a site, its actual position
            // matters more to linked cells than the initial continuous target.
            let group = if ordinary(i) {
                0
            } else {
                choices[i].indices.len()
            };
            if previous_group != Some(group) {
                relax(&mut points, &links, &order[step..]);
                previous_group = Some(group);
            }
        }
        let cell = &circuit.cells[i];
        let mut goal = points[i];
        if !ordinary(i) {
            // Leave room around the high pin counts of hard blocks.
            goal = ((goal.0 + center.0) / 2.0, (goal.1 + center.1) / 2.0);
        }
        if choices[i].demand > 1
            && cell.inputs.is_empty()
            && matches!(cell.kind.as_str(), "truth:0" | "truth:1")
        {
            if let (Some(&net), Some(index)) = (cell.outputs.get("O"), incoming) {
                occupied.restrict_roots(net, choices[i], device, graph, index, &mut reach_budget);
            }
        }
        let (index, writes) =
            occupied.choose(cell, device, choices[i], goal, mix(seed ^ i as u64))?;
        occupied.blocked.clear();
        let site = &device.sites[index];
        occupied.bind(graph, cell, site, writes, incoming);
        points[i] = position(site);
        sites[i] = index;
    }
    Ok(sites)
}
