//! Joint placement and routing for physical candidates. Search proposes trees;
//! configuration and resource checks rebuild the result without its undo log.
mod claims;
mod search;

use super::{pnr, Circuit, Device, Graph, Layout, Net, PinMap, Wire};
use claims::Rules;
use serde_json::Value;
use std::collections::BTreeMap;

type Hop = (Wire, usize);
type Signal = (Net, bool); // logical driver and inversion at this conductor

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

    fn finish(self) -> Result<Self, String> {
        if !self.layouts.is_empty() {
            return Ok(self);
        }
        let reason = if self.exhaustive {
            "no feasible placement and routing for this mapping"
        } else {
            "joint search budget exhausted"
        };
        Err(format!("{reason}: {}", self.conflicts.join("; ")))
    }
}

struct Problem<'a> {
    circuit: &'a Circuit,
    device: &'a Device,
    graph: &'a Graph,
    pins: &'a PinMap,
    rules: Rules,
    index: &'a pnr::Incoming<'a>,
}

impl Problem<'_> {
    fn check(&self, layout: &Layout) -> Result<(), String> {
        let bits = self.device.configure_indexed(
            self.graph,
            self.circuit,
            self.pins,
            layout,
            self.index,
        )?;
        self.rules
            .check(self.circuit, self.device, self.graph, layout, &bits)?;
        Ok(())
    }

    // Beyond the enumeration workspace, propose independent trees using
    // the indexed negotiated router. Never relax the acceptance criteria.
    fn sampled(&self, seed: u64) -> SearchReport {
        let mut result = SearchReport::default();
        for i in 0..4 {
            match pnr::place_route_indexed(
                self.circuit,
                self.device,
                self.graph,
                self.pins,
                seed.wrapping_add(i),
                self.index,
            ) {
                Ok(layout) => {
                    if result
                        .layouts
                        .iter()
                        .any(|other| other.sites == layout.sites && other.routes == layout.routes)
                    {
                        continue;
                    }
                    match self.check(&layout) {
                        Ok(()) => result.layouts.push(layout),
                        Err(reason) => result.reject(reason),
                    }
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
    let problem = Problem {
        circuit,
        device,
        graph,
        pins,
        rules: Rules::read(device, graph, bindings)?,
        index,
    };
    // Limits on candidate lists, active graph and per-witness rechecks,
    // independent of truth-table arity, mode names or optimization profile.
    let pairs = circuit.cells.len().saturating_mul(device.sites.len());
    if pairs > 262_144 || graph.edges.len() + problem.index.len() > 65_536 || device.bits > 1 << 20
    {
        problem.sampled(seed).finish()
    } else {
        search::enumerate(&problem).finish()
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
    Rules::read(device, graph, bindings)?.check(circuit, device, graph, layout, bits)
}
