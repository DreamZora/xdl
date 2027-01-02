//! Early and late passes over one physical design. All corners use the same
//! endpoint contract and constraints; a missing bound is never a zero delay.
mod model;
mod network;
mod report;
pub use model::{ClockPlan, Scenarios};
pub use report::{objectives, Objectives};

use super::{
    analyze, cache::Reuse, estimate, is_clock, Analysis, Circuit, Device, Graph, Layout, Pass,
    TimingIr, Wiring,
};
use crate::fabric::site_writes;
use model::{Bindings, Comb, Corner, Delays, Mode, Range};
use serde::{Serialize, Serializer};
use serde_json::{json, Value};
use std::collections::BTreeMap;

/// Rebind every arc to the placed site's mode, not just the logical function.
/// The v1 estimate remains separate from the optional propagated-clock checks.
pub fn analyze_bound(
    device: &Device,
    graph: &Graph,
    circuit: &Circuit,
    layout: &Layout,
    constraints: &TimingIr,
    bindings: &Value,
) -> Result<Value, String> {
    analyze_with_reuse(device, graph, circuit, layout, constraints, bindings, None)
}

pub(super) fn analyze_with_reuse(
    device: &Device,
    graph: &Graph,
    circuit: &Circuit,
    layout: &Layout,
    constraints: &TimingIr,
    bindings: &Value,
    reuse: Option<&mut Reuse<'_>>,
) -> Result<Value, String> {
    if bindings.is_null() || bindings["schema"] == 1 {
        if !bindings["clock_plan"].is_null() {
            return Err("clock_plan requires schema 2 timing scenarios".into());
        }
        if let Some(cache) = reuse {
            let wiring = Wiring::read(device, graph, circuit, layout, true)?;
            let analysis = Analysis::new(Pass::Legacy(&device.timing), circuit, &wiring);
            return estimate(&device.timing, analysis, constraints, Some(cache));
        }
        return analyze(device, graph, circuit, layout, constraints);
    }
    Prepared::read(bindings)?.evaluate(device, graph, circuit, layout, constraints, reuse)
}

#[cfg(test)]
thread_local! {
    pub(in crate::fabric) static PREPARATIONS: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

/// Prepared once for one immutable graph and board plan. Placements, route
/// delays, clock selections and propagated results remain per candidate.
pub(in crate::fabric) struct Prepared<'a> {
    raw: &'a Value,
    bound: Bindings,
    names: BTreeMap<(super::Wire, usize), usize>,
    validated: std::cell::OnceCell<Result<(), String>>,
}

impl<'a> Prepared<'a> {
    pub(in crate::fabric) fn read(bindings: &'a Value) -> Result<Self, String> {
        if bindings["schema"] != 2 {
            return Err("unknown timing binding schema".into());
        }
        #[cfg(test)]
        PREPARATIONS.set(PREPARATIONS.get() + 1);
        let bound = Bindings::read(bindings)?;
        let names = if bound.scenarios.is_some() {
            bound
                .switches
                .iter()
                .enumerate()
                .map(|(idx, s)| ((s.from, s.index), idx))
                .collect()
        } else {
            BTreeMap::new()
        };
        Ok(Self {
            raw: bindings,
            bound,
            names,
            validated: std::cell::OnceCell::new(),
        })
    }

    /// A candidate-order hint, never a replacement for the actual routed
    /// clock and data checks. Keep conditional and partially known arcs out.
    pub(in crate::fabric) fn switch_maxima(&self) -> BTreeMap<&str, u32> {
        let mut maxima = BTreeMap::new();
        let Some(model) = &self.bound.scenarios else {
            return maxima;
        };
        for switch in &self.bound.switches {
            let latest = model.corners.values().try_fold(0, |worst, corner| {
                let Range::Both([_, late]) = *corner.switches.get(&switch.name)? else {
                    return None;
                };
                Some(worst.max(late))
            });
            if let Some(delay) = latest {
                maxima.insert(switch.name.as_str(), delay);
            }
        }
        for edge in model
            .corners
            .values()
            .flat_map(|corner| &corner.clock_edges)
        {
            maxima.remove(edge.switch.as_str());
        }
        maxima
    }

    /// Upper envelope of a single-output combinational mode, in physical
    /// pin space. An unused input can become active in another cover.
    pub(in crate::fabric) fn site_maxima(&self) -> Vec<Option<u32>> {
        let Some(model) = &self.bound.scenarios else {
            return Vec::new();
        };
        let mut maxima = BTreeMap::new();
        for (name, mode) in &self.bound.modes {
            let Some(output) = mode.ports.get("O") else {
                continue;
            };
            if mode.ports.len() < 2
                || mode
                    .ports
                    .keys()
                    .any(|pin| pin != "O" && !pin.starts_with('I'))
            {
                continue;
            }
            let latest = model.corners.values().try_fold(0, |worst, corner| {
                let arcs = &corner.cells.get(name)?.comb;
                let mut latest = worst;
                for (pin, from) in &mode.ports {
                    if pin == "O" {
                        continue;
                    }
                    let Range::Both([_, late]) = *arcs.get(from)?.get(output)?.delay()? else {
                        return None;
                    };
                    latest = latest.max(late);
                }
                Some(latest)
            });
            if let Some(delay) = latest {
                maxima.insert(name, delay);
            }
        }
        self.bound
            .sites
            .iter()
            .map(|site| maxima.get(&site.mode).copied())
            .collect()
    }

    pub(in crate::fabric) fn analyze(
        &self,
        device: &Device,
        graph: &Graph,
        circuit: &Circuit,
        layout: &Layout,
        constraints: &TimingIr,
    ) -> Result<Value, String> {
        self.evaluate(device, graph, circuit, layout, constraints, None)
    }

    fn evaluate(
        &self,
        device: &Device,
        graph: &Graph,
        circuit: &Circuit,
        layout: &Layout,
        constraints: &TimingIr,
        mut reuse: Option<&mut Reuse<'_>>,
    ) -> Result<Value, String> {
        let bound = &self.bound;
        if layout.sites.len() != circuit.cells.len() {
            return Err("timing requires a complete placement".into());
        }
        let mut modes = Vec::new();
        for (cell, &id) in circuit.cells.iter().zip(&layout.sites) {
            let name = &bound.sites.get(id).ok_or("missing site binding")?.mode;
            let mode = bound.modes.get(name).ok_or("missing mode binding")?;
            if mode.kind != cell.kind {
                return Err(format!(
                    "{}: mode {name} does not implement {}",
                    cell.name, cell.kind
                ));
            }
            for pin in cell.inputs.keys().chain(cell.outputs.keys()) {
                if !mode.ports.contains_key(pin) {
                    return Err(format!(
                        "{}: mode {name} has no binding for {pin}",
                        cell.name
                    ));
                }
            }
            modes.push((name, mode));
        }
        let tables: Vec<_> = modes.iter().map(|(_, mode)| &mode.timing).collect();
        let wiring = Wiring::read(
            device,
            graph,
            circuit,
            layout,
            bound.scenarios.is_some() || reuse.is_some(),
        )?;
        let base = Analysis::new(Pass::Placed(&tables), circuit, &wiring);
        let mut result = estimate(&device.timing, base, constraints, reuse.as_deref_mut())?;
        let Some(model) = &bound.scenarios else {
            if bound.clock_plan.is_some() {
                return Err("clock_plan requires timing scenarios".into());
            }
            return Ok(result);
        };
        let no_plan = ClockPlan::default();
        let plan = bound.clock_plan.as_ref().unwrap_or(&no_plan);
        for (name, release) in &plan.releases {
            if release.min_ps > release.max_ps
                || !constraints.clocks.contains_key(&release.clock)
                || constraints.io.contains_key(name)
            {
                return Err(format!("{name}: invalid or conflicting release budget"));
            }
            if !wiring.routes.iter().any(|r| {
                r.to_pin == "ARST"
                    && circuit.cells[r.from].kind == "input"
                    && circuit.cells[r.from].name == *name
            }) {
                return Err(format!("{name}: no direct asynchronous reset load"));
            }
        }
        self.validated
            .get_or_init(|| model.check(device, bound, self.raw))
            .as_ref()
            .map_err(Clone::clone)?;
        let mut routes = Vec::new();
        for hops in &wiring.paths {
            let mut path = Vec::with_capacity(hops.len());
            for &(from, index) in hops {
                let id = self
                    .names
                    .get(&(from, index))
                    .ok_or("missing switch binding")?;
                let switch = &bound.switches[*id];
                let edge = graph.edges[from as usize][index];
                if edge.to != switch.to {
                    return Err(format!("{}: stale switch binding", switch.name));
                }
                path.push((switch.name.as_str(), edge.invert));
            }
            routes.push(path);
        }
        let network = if let Some(network) = &model.network {
            let inputs = network::Routes {
                bindings: bound,
                raw: self.raw,
                graph,
                circuit,
                wiring: &wiring,
                paths: &routes,
                device,
                layout,
                ir: constraints,
            };
            Some(network.analyze(inputs, plan)?)
        } else if !plan.references_hz.is_empty() || !plan.events.is_empty() {
            return Err("board clock sources require a device clock network".into());
        } else {
            None
        };
        let mut bits = BTreeMap::new();
        if model.corners.values().any(|c| !c.clock_edges.is_empty()) {
            // Configuration has already passed Device::configure. Reconstruct the
            // actual bit values; presence on one branch is not a gate condition.
            bits.extend(device.ones.iter().map(|&bit| (bit, true)));
            let mut set = |write| {
                bits.insert(write >> 1, write & 1 != 0);
            };
            for (cell, &id) in circuit.cells.iter().zip(&layout.sites) {
                for write in site_writes(cell, &device.sites[id])? {
                    set(write);
                }
            }
            for &(from, index) in layout.routes.values().flatten() {
                for &write in graph.settings(graph.edges[from as usize][index]) {
                    set(write);
                }
            }
        }
        let mut summary = report::Summary::default();
        for (name, corner) in &model.corners {
            let mut view = View {
                cells: modes
                    .iter()
                    .map(|&(name, mode)| (name.as_str(), mode, corner.cells.get(name)))
                    .collect(),
                pad_sources: BTreeMap::new(),
                routes: Vec::new(),
                clocks: BTreeMap::new(),
            };
            view.bind_routes(&wiring, &routes, corner, &bits, network.as_ref());
            if let Some(cache) = reuse.as_deref_mut().filter(|cache| !cache.rerouted) {
                let old = &cache.report()["scenarios"]["corners"][name];
                if view.same_clock_paths(old) {
                    summary.retain(name, old)?;
                    cache.reused_corners.push(name.clone());
                    continue;
                }
            }
            let corner_report =
                report::evaluate(name, model, &view, circuit, &wiring, constraints, plan)?;
            summary.add(name, corner_report);
        }
        let mut checks = summary.finish();
        if let Some(network) = network {
            checks["network"] = network.report;
        }
        checks["source"] = json!(model.source);
        checks["routes"] = json!(routes
            .iter()
            .map(|path| path.iter().map(|&(name, _)| name).collect::<Vec<_>>())
            .collect::<Vec<_>>());
        result["scenarios"] = checks;
        Ok(result)
    }
}

/// Each side requires evidence on every segment and every active source.
/// The zero-length path is distinct from a missing measurement.
#[derive(Clone, Copy, Default)]
struct Window {
    min: Option<i64>,
    max: Option<i64>,
}

impl Window {
    const DIRECT: Self = Self {
        min: Some(0),
        max: Some(0),
    };

    fn measured(range: Option<&Range>) -> Self {
        let (min, max) = match range.copied() {
            Some(Range::Both([a, b])) => (Some(a), Some(b)),
            Some(Range::Early { min }) => (Some(min), None),
            Some(Range::Late { max }) => (None, Some(max)),
            None => return Self::default(),
        };
        Self {
            min: min.map(i64::from),
            max: max.map(i64::from),
        }
    }

    fn bound(self, early: bool) -> Option<i64> {
        if early {
            self.min
        } else {
            self.max
        }
    }

    fn series(self, next: Self) -> Self {
        Self {
            min: self.min.zip(next.min).map(|(a, b)| a + b),
            max: self.max.zip(next.max).map(|(a, b)| a + b),
        }
    }

    fn envelope(self, other: Self) -> Self {
        Self {
            min: self.min.zip(other.min).map(|(a, b)| a.min(b)),
            max: self.max.zip(other.max).map(|(a, b)| a.max(b)),
        }
    }
}

impl Serialize for Window {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        if self.min.is_none() && self.max.is_none() {
            // Preserve the original null for a wholly unknown path.
            serializer.serialize_none()
        } else {
            [self.min, self.max].serialize(serializer)
        }
    }
}

struct ClockPath {
    rise: Window,
    fall: Window,
}

pub(super) struct View<'a> {
    cells: Vec<(&'a str, &'a Mode, Option<&'a Delays>)>,
    pad_sources: BTreeMap<usize, usize>,
    routes: Vec<Window>,
    clocks: BTreeMap<usize, ClockPath>,
}

impl View<'_> {
    // Data-only parameter edits cannot change the physical cell or wire
    // delays. Compare both propagated transitions for every clock receiver,
    // including missing paths, after selecting all actual conditional arcs.
    fn same_clock_paths(&self, old: &Value) -> bool {
        let Some(checks) = old["checks"].as_array() else {
            return false;
        };
        // Even a missing source arc can mask a changed wire delay. The wire
        // table is reported independently of complete clock insertions.
        if old["routes_ps"] != json!(self.routes) {
            return false;
        }
        let pulses = checks.iter().filter(|row| row["check"] == "pulse_high");
        let mut observed = 0;
        for row in pulses {
            let path = &row["path"];
            let Some(index) = path["clock_route"].as_u64() else {
                return false;
            };
            let Some(current) = self.clocks.get(&(index as usize)) else {
                return false;
            };
            if json!(current.rise) != path["rise_ps"] || json!(current.fall) != path["fall_ps"] {
                return false;
            }
            observed += 1;
        }
        observed == self.clocks.len()
    }

    fn bind_routes(
        &mut self,
        wiring: &Wiring<'_>,
        paths: &[Vec<(&str, bool)>],
        corner: &Corner,
        bits: &BTreeMap<u32, bool>,
        network: Option<&network::Verified<'_>>,
    ) {
        let mut selected = BTreeMap::new();
        for edge in &corner.clock_edges {
            if bits.get(&edge.bit).copied().unwrap_or(false) == edge.value {
                selected.insert((edge.switch.as_str(), edge.rising), edge.delay_ps);
            }
        }
        for (id, route) in wiring.routes.iter().enumerate() {
            // Wiring walks this specific sink back to its physical driver.
            // An empty path means equal wire IDs, not a zero-valued switch.
            let (_, sink, table) = self.cells[route.to];
            if sink.kind == "output"
                && route.to_pin == "I"
                && route.from_pin == "Q"
                && paths[id].is_empty()
            {
                let pad = table.and_then(|t| t.comb.get(sink.physical("I"))?.get("PAD"));
                if matches!(pad, Some(Comb::Pad { included_in_tcq }) if included_in_tcq == self.cells[route.from].0)
                {
                    self.pad_sources.insert(route.to, route.from);
                }
            }
            let clock = is_clock(route.to_pin);
            let delay = |path: &[(&str, bool)], mut rising| {
                let mut ps = Window::DIRECT;
                for &(name, invert) in path {
                    rising ^= invert;
                    let value = if clock {
                        selected.get(&(name, rising))
                    } else {
                        None
                    };
                    let range = value.or_else(|| corner.switches.get(name));
                    ps = ps.series(Window::measured(range));
                }
                ps
            };
            let rise = delay(&paths[id], true);
            self.routes.push(rise);
            if clock {
                let pad = self.comb(route.from, "PAD", route.from_pin);
                let mut clock = ClockPath {
                    rise: pad.series(rise),
                    fall: pad.series(delay(&paths[id], false)),
                };
                // All sources used by the board must meet the same logical
                // waveform. A missing spare arc must survive this envelope.
                if let Some(inputs) = network.and_then(|n| n.alternatives.get(&id)) {
                    for alt in inputs {
                        let pad = corner
                            .cells
                            .get(alt.mode)
                            .and_then(|t| t.comb.get("PAD")?.get(alt.output)?.delay());
                        let branch =
                            |rising| Window::measured(pad).series(delay(&alt.switches, rising));
                        clock.rise = clock.rise.envelope(branch(true));
                        clock.fall = clock.fall.envelope(branch(false));
                    }
                }
                self.clocks.insert(id, clock);
            }
        }
    }

    fn comb(&self, cell: usize, from: &str, to: &str) -> Window {
        let (_, mode, table) = self.cells[cell];
        Window::measured(table.and_then(|t| {
            t.comb
                .get(mode.physical(from))?
                .get(mode.physical(to))?
                .delay()
        }))
    }

    pub(super) fn declared(&self, cell: usize, from: &str, to: &str) -> bool {
        let (_, mode, _) = self.cells[cell];
        mode.timing
            .comb
            .get(from)
            .is_some_and(|out| out.contains_key(to))
            || mode
                .adder_arcs
                .get(mode.physical(from))
                .is_some_and(|out| out.contains(mode.physical(to)))
    }

    pub(super) fn arc(
        &self,
        cell: usize,
        kind: &str,
        from: &str,
        to: &str,
        early: bool,
    ) -> Option<i64> {
        let (_, mode, table) = self.cells[cell];
        let table = table?;
        match kind {
            "recovery" if early => Some(-i64::from(*table.removal.get(mode.physical(from))?)),
            "recovery" => Some(i64::from(*table.recovery.get(mode.physical(from))?)),
            "setup" if early => Some(-i64::from(*table.hold.get(mode.physical(from))?)),
            "setup" => Some(i64::from(*table.setup.get(mode.physical(from))?)),
            "tcq" => Window::measured(table.tcq.get(mode.physical(to))).bound(early),
            "comb" if to == "PAD" => match self.pad_sources.get(&cell) {
                Some(&owner) => self.arc(owner, "tcq", "CLK", "Q", early).map(|_| 0),
                None => self.comb(cell, from, to).bound(early),
            },
            _ => self.comb(cell, from, to).bound(early),
        }
    }

    pub(super) fn insertion(&self, route: usize, rising: bool, early: bool) -> Option<i64> {
        let clock = self.clocks.get(&route)?;
        let transition = if rising { clock.rise } else { clock.fall };
        transition.bound(early)
    }

    pub(super) fn route(&self, id: usize, early: bool) -> Option<i64> {
        self.routes[id].bound(early)
    }
}
