//! Joint placement and routing for physical candidates. Search proposes trees;
//! configuration and resource checks rebuild the result without its undo log.
mod claims;
mod order;
mod search;
#[cfg(test)]
mod tests;
mod witness;

use super::{
    configure::{Packed, Values},
    pnr, Circuit, Device, Graph, Layout, Net, PinMap, Wire,
};
use claims::Rules;
use serde_json::Value;
use std::collections::BTreeMap;

const SAMPLE_BITS: u32 = 1 << 20;

type Hop = (Wire, usize);
type Signal = (Net, bool); // logical driver and inversion at this conductor

/// Accumulate attempts across covers, including those with no accepted layout.
#[derive(Default, serde::Serialize)]
pub(super) struct Trials {
    site: u64,
    edge: u64,
    reordered_rows: usize,
    pub first_checked: Option<String>,
    #[serde(skip)]
    pub sampled: bool,
    #[serde(skip)]
    order: order::Order,
    #[serde(skip)]
    sites: BTreeMap<usize, order::SiteOrder>,
    #[serde(skip)]
    pub route_attempts: usize,
    #[serde(skip)]
    pub mode_attempts: usize,
}

#[derive(Debug, Default)]
pub struct SearchReport {
    pub layouts: Vec<Layout>,
    /// Representative failed choices encountered before or between solutions.
    pub conflicts: Vec<String>,
    /// False for a truncated enumeration or a heuristic search.
    pub exhaustive: bool,
}

impl SearchReport {
    fn reject(&mut self, reason: String) {
        if self.conflicts.len() < 16 && !self.conflicts.contains(&reason) {
            self.conflicts.push(reason);
        }
    }

    pub(super) fn empty_reason(&self) -> String {
        let reason = if self.exhaustive {
            "no feasible placement and routing for this mapping"
        } else {
            "joint search budget exhausted"
        };
        format!("{reason}: {}", self.conflicts.join("; "))
    }
}

struct Problem<'a> {
    circuit: &'a Circuit,
    device: &'a Device,
    graph: &'a Graph,
    pins: &'a PinMap,
    rules: &'a Rules,
    index: &'a pnr::Incoming<'a>,
}

impl Problem<'_> {
    // A depth-first witness can make hundreds of turns to reach an
    // adjacent pin. Try one fresh negotiation on the recovered sites.
    // Keep the original proposals for fallback and explicit ranking.
    fn shorten_recovery(&self, result: &mut SearchReport, seed: u64, work: &mut Trials) {
        let Some(first) = result.layouts.first() else {
            return;
        };
        if !first.routes.values().any(|path| path.len() > 1) {
            return;
        }
        work.route_attempts += 1;
        let Ok(short) = pnr::route_fixed(
            self.circuit,
            self.device,
            self.graph,
            &first.sites,
            seed,
            self.index,
        ) else {
            return;
        };
        let length = |layout: &Layout| layout.routes.values().map(Vec::len).sum::<usize>();
        if length(&short) >= length(first) {
            return;
        }
        if let Some(i) = result
            .layouts
            .iter()
            .position(|prior| prior.sites == short.sites && prior.routes == short.routes)
        {
            result.layouts[..=i].rotate_right(1);
        } else {
            // A shorter path may violate a capacity, enable an unintended
            // driver or claim a remote field. Never discard a valid witness.
            match self.check(&short) {
                Ok(()) => result.layouts.insert(0, short),
                Err(reason) => result.reject(reason),
            }
        }
    }

    fn check(&self, layout: &Layout) -> Result<(), String> {
        let bits = self.device.configure_packed(
            self.graph,
            self.circuit,
            self.pins,
            layout,
            self.index,
        )?;
        self.rules
            .check(self.circuit, self.device, self.graph, layout, |addr| {
                bits.bit(addr)
            })?;
        Ok(())
    }

    fn submit(&self, result: &mut SearchReport, layout: Layout) {
        if result
            .layouts
            .iter()
            .any(|other| other.sites == layout.sites && other.routes == layout.routes)
        {
            return;
        }
        match self.check(&layout) {
            Ok(()) => result.layouts.push(layout),
            Err(reason) => result.reject(reason),
        }
    }

    // Keep all four original route proposals. An identical terminal map
    // lets us also propose different sites on these same trees. Their
    // settings, occupancy and physical timing can still invalidate them.
    fn sampled(&self, seed: u64, work: &mut Trials) -> SearchReport {
        let mut result = SearchReport::default();
        for i in 0..4 {
            work.route_attempts += 1;
            match pnr::place_route_indexed(
                self.circuit,
                self.device,
                self.graph,
                self.pins,
                seed.wrapping_add(i),
                self.index,
            ) {
                Ok(layout) => {
                    for rank in 0..2 {
                        if work.sites.is_empty()
                            || !layout.sites.iter().any(|&id| {
                                work.sites
                                    .get(&id)
                                    .is_some_and(|order| order.preferred[rank] != id)
                            })
                        {
                            continue;
                        }
                        let mut proposal = layout.clone();
                        for site in &mut proposal.sites {
                            if let Some(order) = work.sites.get(site) {
                                *site = order.preferred[rank];
                            }
                        }
                        work.mode_attempts += 1;
                        self.submit(&mut result, proposal);
                    }
                    self.submit(&mut result, layout);
                }
                Err(reason) => result.reject(reason),
            }
        }
        result
    }
}

/// Enumerate irredundant route trees, not unused programmable branches. A
/// caller comparing alternatives should retain the completeness indicator.
pub fn solve_with_report(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    pins: &PinMap,
    bindings: &Value,
    seed: u64,
) -> Result<SearchReport, String> {
    solve_indexed(
        circuit,
        device,
        graph,
        pins,
        bindings,
        seed,
        &pnr::Incoming::new(graph),
    )
}

pub(super) fn solve_indexed(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    pins: &PinMap,
    bindings: &Value,
    seed: u64,
    index: &pnr::Incoming<'_>,
) -> Result<SearchReport, String> {
    index.check_graph(graph)?;
    pnr::check_bindings(circuit, pins)?;
    let result = Decisions::new(device, graph, bindings)?.search(
        circuit,
        pins,
        seed,
        index,
        &mut Trials::default(),
    );
    if result.layouts.is_empty() {
        return Err(result.empty_reason());
    }
    Ok(result)
}

/// Immutable declarations for one physical graph and binding revision. No
/// placement, board pins, configuration bits or verifier state are retained.
pub(super) struct Decisions<'a> {
    device: &'a Device,
    graph: &'a Graph,
    rules: Rules,
}

impl<'a> Decisions<'a> {
    pub(super) fn new(
        device: &'a Device,
        graph: &'a Graph,
        bindings: &Value,
    ) -> Result<Self, String> {
        let rules = Rules::read(device, graph, bindings)?;
        Ok(Self {
            device,
            graph,
            rules,
        })
    }

    pub(super) fn pools(&self) -> &BTreeMap<String, u64> {
        &self.rules.pools
    }

    /// Only valid for a checked route on a named graph.
    pub(super) fn switch_name(&self, hop: Hop) -> &str {
        &self.rules.switches[&hop].name
    }

    pub(super) fn solve_indexed(
        &self,
        circuit: &Circuit,
        pins: &PinMap,
        seed: u64,
        index: &pnr::Incoming<'_>,
        work: &mut Trials,
    ) -> Result<SearchReport, String> {
        index.check_graph(self.graph)?;
        pnr::check_bindings(circuit, pins)?;
        Ok(self.search(circuit, pins, seed, index, work))
    }

    fn search(
        &self,
        circuit: &Circuit,
        pins: &PinMap,
        seed: u64,
        index: &pnr::Incoming<'_>,
        work: &mut Trials,
    ) -> SearchReport {
        let problem = Problem {
            circuit,
            device: self.device,
            graph: self.graph,
            pins,
            rules: &self.rules,
            index,
        };
        // Limits on candidate lists, active graph and per-witness rechecks,
        // independent of truth-table arity, mode names or optimization profile.
        let pairs = circuit.cells.len().saturating_mul(self.device.sites.len());
        if pairs > 262_144 || self.graph.edges.len() + index.len() > search::MAX_GRAPH {
            work.sampled = true;
            problem.sampled(seed, work)
        } else if self.device.bits > SAMPLE_BITS {
            work.sampled = true;
            let mut sampled = problem.sampled(seed, work);
            // A long transfer need not imply a large routing graph. Only
            // repair a failed sample, never change an existing proposal.
            if sampled.layouts.is_empty() {
                let repair = search::enumerate(&problem, work);
                sampled.layouts = repair.layouts;
                for conflict in repair.conflicts {
                    sampled.reject(conflict);
                }
                problem.shorten_recovery(&mut sampled, seed, work);
            }
            sampled
        } else {
            search::enumerate(&problem, work)
        }
    }

    /// Reconstruct active conductors, phases and charges for these bits even
    /// when the preceding layout used the same sites or logical nets.
    pub(super) fn verify_bits(
        &self,
        circuit: &Circuit,
        layout: &Layout,
        bits: &[u8],
    ) -> Result<BTreeMap<String, u64>, String> {
        if bits.len() != self.device.bits as usize {
            return Err("incomplete configuration or placement".into());
        }
        self.rules
            .check(circuit, self.device, self.graph, layout, |addr| bits[addr])
    }

    pub(super) fn verify_packed(
        &self,
        circuit: &Circuit,
        layout: &Layout,
        bits: &Packed,
    ) -> Result<BTreeMap<String, u64>, String> {
        self.rules
            .check(circuit, self.device, self.graph, layout, |addr| {
                bits.bit(addr)
            })
    }
}

pub fn solve(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    pins: &PinMap,
    bindings: &Value,
    seed: u64,
) -> Result<Vec<Layout>, String> {
    Ok(solve_with_report(circuit, device, graph, pins, bindings, seed)?.layouts)
}

/// Check resource ownership for a layout whose pad bindings are implicit.
/// Delivery must validate the original board constraints, not infer them.
pub fn verify(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    layout: &Layout,
    bindings: &Value,
) -> Result<BTreeMap<String, u64>, String> {
    let pins = circuit
        .cells
        .iter()
        .zip(&layout.sites)
        .filter_map(|(cell, &slot)| Some((cell.name.clone(), device.sites.get(slot)?.pad.clone()?)))
        .collect();
    let bits = device.configure(graph, circuit, &pins, layout)?;
    verify_bits(circuit, device, graph, layout, bindings, &bits)
}

/// Recount actual usage after configure_indexed checked this same candidate
/// against the original board constraints and produced these settings.
pub fn verify_bits(
    circuit: &Circuit,
    device: &Device,
    graph: &Graph,
    layout: &Layout,
    bindings: &Value,
    bits: &[u8],
) -> Result<BTreeMap<String, u64>, String> {
    Decisions::new(device, graph, bindings)?.verify_bits(circuit, layout, bits)
}
