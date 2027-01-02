//! Routed timing. The v1 report uses an ideal reference. Optional device
//! scenarios add independent early/late propagation and actual clock paths.
mod cache;
pub use cache::{analyze_incremental, TimingCache};
mod composite;
pub use composite::Composite;
mod paths;
mod routing;
mod scenarios;
pub(super) use scenarios::Prepared;
#[cfg(test)]
pub(super) use scenarios::PREPARATIONS;
pub use scenarios::{analyze_bound, objectives, ClockPlan, Objectives, Scenarios};

use super::{Cell, Circuit, Device, Graph, Layout, Net, Wire};
use crate::timing::TimingIr;
use paths::{Arrival, Group, Launch, Path, Trace};
use routing::{Route, Wiring};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, VecDeque};

/// Optional maximum-delay tables. An old pack has no cell timing information.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Model {
    pub source: String,
    pub cells: BTreeMap<String, CellDelays>,
    #[serde(default)]
    pub composite: Composite,
}

/// Per-mode device data in integer ps. Setup is signed; propagation is positive.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct CellDelays {
    pub setup: BTreeMap<String, i32>,
    pub tcq: BTreeMap<String, u32>,
    pub comb: BTreeMap<String, BTreeMap<String, u32>>,
}

#[derive(Serialize)]
struct Arc<'a> {
    cell: usize,
    kind: &'static str,
    from: &'a str,
    to: &'a str,
    delay_ps: Option<i64>,
}

fn base_port(name: &str) -> &str {
    name.split_once('[').map_or(name, |(port, _)| port)
}

// These are logical pin contracts, independent of physical site spelling.
// A read-old RAM launches on the read clock, even with a shared clock net.
fn clock_pin(cell: &Cell, pin: &str) -> Option<&'static str> {
    match cell.kind.as_str() {
        kind if register(kind) => Some("CLK"),
        kind if kind.starts_with("ram_hold_") => Some("CLK"),
        kind if ram(kind) => Some(if pin.starts_with(['R', 'Q']) {
            "RCLK"
        } else {
            "WCLK"
        }),
        _ => None,
    }
}

fn ram(kind: &str) -> bool {
    [
        "ram_old_",
        "ram_new_",
        "ram_fall_",
        "ram_hold_",
        "ram_collision_undefined_",
    ]
    .into_iter()
    .any(|prefix| kind.starts_with(prefix))
}

fn register(kind: &str) -> bool {
    super::discrete_register(kind)
        || super::SAMPLED.contains(&kind)
        || kind.starts_with("clocked_product:")
}

fn logic(kind: &str) -> bool {
    kind == "lut" || kind.starts_with("truth:") || kind.starts_with("table_tree:")
}

fn word_logic(kind: &str) -> bool {
    kind.starts_with("product:") || kind.starts_with("adder:")
}

fn combinational(cell: &Cell) -> bool {
    (logic(&cell.kind) || cell.kind.starts_with("umul_") || word_logic(&cell.kind))
        && !cell.inputs.is_empty()
}

fn is_clock(pin: &str) -> bool {
    matches!(pin, "CLK" | "RCLK" | "WCLK")
}

enum Pass<'a> {
    Legacy(&'a Model),
    Placed(&'a [&'a CellDelays]),
    Corner(&'a scenarios::View<'a>, bool),
}

struct Analysis<'a> {
    pass: Pass<'a>,
    circuit: &'a Circuit,
    wiring: &'a Wiring<'a>,
    arcs: Vec<Arc<'a>>,
    trace: Trace,
    arrivals: BTreeMap<Net, Group<'a>>,
}

impl<'a> Analysis<'a> {
    fn new(pass: Pass<'a>, circuit: &'a Circuit, wiring: &'a Wiring<'a>) -> Self {
        Self {
            pass,
            circuit,
            wiring,
            arcs: vec![],
            trace: Trace::default(),
            arrivals: BTreeMap::new(),
        }
    }

    fn delay(&self, cell: usize, kind: &str, from: &str, to: &str) -> Option<i64> {
        let table = match self.pass {
            Pass::Legacy(model) => model.cells.get(&self.circuit.cells[cell].kind)?,
            Pass::Placed(tables) => tables[cell],
            Pass::Corner(view, early) => return view.arc(cell, kind, from, to, early),
        };
        match kind {
            "recovery" => None,
            "setup" => table.setup.get(from).copied().map(i64::from),
            "tcq" => table
                .tcq
                .get(to)
                .filter(|&&ps| ps > 0)
                .copied()
                .map(i64::from),
            _ => table
                .comb
                .get(from)?
                .get(to)
                .filter(|&&ps| ps > 0)
                .copied()
                .map(i64::from),
        }
    }

    fn arc(&mut self, cell: usize, kind: &'static str, from: &'a str, to: &'a str) -> usize {
        let delay_ps = self.delay(cell, kind, from, to);
        let id = self.arcs.len();
        self.arcs.push(Arc {
            cell,
            kind,
            from,
            to,
            delay_ps,
        });
        id
    }

    fn primary(&self, cell: &Cell, pin: &str) -> Result<&'a str, String> {
        let net = cell
            .inputs
            .get(pin)
            .ok_or_else(|| format!("{}: missing {pin}", cell.name))?;
        self.wiring
            .clocks
            .get(net)
            .copied()
            .ok_or_else(|| format!("{}.{}: no direct clock source on net {net}", cell.name, pin))
    }

    fn launch(&mut self, index: usize, pin: &'a str, net: Net) -> Result<(), String> {
        let cell = &self.circuit.cells[index];
        let (launch, arc) = match cell.kind.as_str() {
            "input" => (
                Launch::Input(base_port(&cell.name)),
                Some(self.arc(index, "comb", "PAD", pin)),
            ),
            "clock" => (
                Launch::PadClock(&cell.name),
                Some(self.arc(index, "comb", "PAD", pin)),
            ),
            kind if logic(kind) && cell.inputs.is_empty() => (Launch::Constant, None),
            _ => {
                let clock = clock_pin(cell, pin)
                    .ok_or_else(|| format!("{}: unknown timing boundary", cell.name))?;
                let name = self.primary(cell, clock)?;
                (
                    Launch::Clock(name, !cell.kind.ends_with("_falling")),
                    Some(self.arc(index, "tcq", clock, pin)),
                )
            }
        };
        let mut arrival = self
            .trace
            .start(index, arc.map(|i| (i, self.arcs[i].delay_ps)));
        if let (Launch::Clock(_, rising), Some(id), Pass::Corner(view, early)) =
            (launch, arc, &self.pass)
        {
            let route = self.wiring.sinks[index][self.arcs[id].from];
            arrival.delay_ps = arrival
                .delay_ps
                .zip(view.insertion(route, rising, *early))
                .map(|(data, clock)| data + clock);
        }
        self.arrivals
            .entry(net)
            .or_default()
            .insert((launch, arrival.delay_ps.is_none()), arrival);
        Ok(())
    }

    fn extend(&mut self, route: usize, arc: Option<usize>, result: &mut Group<'a>) {
        let segment = &self.wiring.routes[route];
        let wire = match self.pass {
            Pass::Corner(view, early) => view.route(route, early),
            _ => segment.delay_ps,
        };
        let delay = match arc {
            Some(i) => wire.zip(self.arcs[i].delay_ps).map(|(a, b)| a + b),
            None => wire,
        };
        for (&(launch, _), &source) in &self.arrivals[&segment.net] {
            let delay_ps = source.delay_ps.zip(delay).map(|(a, b)| a + b);
            let key = (launch, delay_ps.is_none());
            if result.get(&key).is_some_and(|old| match self.pass {
                Pass::Corner(_, true) => old.delay_ps <= delay_ps,
                _ => old.delay_ps >= delay_ps,
            }) {
                continue;
            }
            let tail = self.trace.step(source.tail, route, arc);
            result.insert(
                key,
                Arrival {
                    from: source.from,
                    delay_ps,
                    tail,
                },
            );
        }
    }

    // A carry propagates toward higher bits. CI can affect every sum bit,
    // and every operand bit can affect QCO. Neither is a numbered data pin.
    // A physical arc beyond the logical cone still needs both timing bounds.
    fn combine(&mut self, index: usize) -> Result<(), String> {
        let cell = &self.circuit.cells[index];
        let product = cell.kind.starts_with("umul_");
        let adder = cell.kind.starts_with("adder:");
        for (out, &net) in &cell.outputs {
            let mut group = Group::new();
            for input in cell.inputs.keys() {
                let arc = self.arc(index, "comb", input, out);
                if (product || adder && input != "CI" && out != "QCO")
                    && self.arcs[arc].delay_ps.is_none()
                {
                    let bit = |pin: &str| {
                        let role = if adder { "adder" } else { "product" };
                        pin.get(1..)
                            .and_then(|s| s.parse::<usize>().ok())
                            .ok_or_else(|| format!("invalid {role} pin {pin}"))
                    };
                    if bit(input)? > bit(out)?
                        && !matches!(self.pass, Pass::Corner(view, _) if adder && view.declared(index, input, out))
                    {
                        self.arcs.pop();
                        continue;
                    }
                }
                let route = self.wiring.sinks[index][input.as_str()];
                self.extend(route, Some(arc), &mut group);
            }
            if group.is_empty() {
                return Err(format!("{}.{}: no timing sources", cell.name, out));
            }
            self.arrivals.insert(net, group);
        }
        Ok(())
    }

    // Levelize only combinational cells. Registers and synchronous RAMs are
    // independent launch/capture boundaries, including self-feedback paths.
    fn propagate(&mut self) -> Result<(), String> {
        let mut pending = vec![0; self.circuit.cells.len()];
        let mut next = vec![Vec::new(); pending.len()];
        let mut queue = VecDeque::new();
        for (index, cell) in self.circuit.cells.iter().enumerate() {
            if combinational(cell) {
                pending[index] = cell.inputs.len();
                for &route in self.wiring.sinks[index].values() {
                    next[self.wiring.routes[route].from].push(index);
                }
            } else {
                for (pin, &net) in &cell.outputs {
                    self.launch(index, pin, net)?;
                }
                queue.push_back(index);
            }
        }
        while let Some(index) = queue.pop_front() {
            for &child in &next[index] {
                pending[child] -= 1;
                if pending[child] == 0 {
                    self.combine(child)?;
                    queue.push_back(child);
                }
            }
        }
        if let Some(index) = pending.iter().position(|&n| n != 0) {
            return Err(format!(
                "{}: combinational cycle in timing graph",
                self.circuit.cells[index].name
            ));
        }
        Ok(())
    }

    fn endpoints(
        &mut self,
        ir: &'a TimingIr,
        mut prior: cache::SavedPaths<'a>,
    ) -> Result<Vec<Path<'a>>, String> {
        let mut paths = Vec::new();
        for (index, cell) in self.circuit.cells.iter().enumerate() {
            for pin in cell.inputs.keys() {
                let (capture, arc) = if cell.kind == "output" {
                    (None, Some(self.arc(index, "comb", pin, "PAD")))
                } else if is_clock(pin) {
                    (Some(self.primary(cell, pin)?), None)
                } else if let Some(clock) = clock_pin(cell, pin) {
                    let check = if pin == "ARST" { "recovery" } else { "setup" };
                    (
                        Some(self.primary(cell, clock)?),
                        Some(self.arc(index, check, pin, clock)),
                    )
                } else {
                    continue;
                };
                // Allocate the terminal arc above even on a hit: its ordinal is
                // part of the path report and must match a clean traversal.
                if let Some(saved) = prior.remove(&(index, pin.as_str())) {
                    paths.extend(saved);
                    continue;
                }
                let route = self.wiring.sinks[index][pin.as_str()];
                let mut group = Group::new();
                self.extend(route, arc, &mut group);
                for ((launch, _), arrival) in group {
                    paths.push(self.trace.finish(
                        &self.wiring.routes[route],
                        launch,
                        capture,
                        arrival,
                        cell,
                        ir,
                    ));
                }
            }
        }
        Ok(paths)
    }
}

/// Inspect the same selected switches that passed `Device::configure`. Only a
/// fully characterized data path and a common constrained clock give a margin.
pub fn analyze(
    device: &Device,
    graph: &Graph,
    circuit: &Circuit,
    layout: &Layout,
    constraints: &TimingIr,
) -> Result<Value, String> {
    let wiring = Wiring::read(device, graph, circuit, layout, false)?;
    estimate(
        &device.timing,
        Analysis::new(Pass::Legacy(&device.timing), circuit, &wiring),
        constraints,
        None,
    )
}

fn estimate<'a, 'prior: 'a>(
    model: &Model,
    mut analysis: Analysis<'a>,
    constraints: &'a TimingIr,
    reuse: Option<&mut cache::Reuse<'prior>>,
) -> Result<Value, String> {
    if (!model.cells.is_empty()
        || !model.composite.previous.is_empty()
        || !model.composite.next.is_empty())
        && model.source.trim().is_empty()
    {
        return Err("device timing table lacks a source".into());
    }
    let saved = if let Some(cache) = reuse {
        if !cache.rerouted {
            let mut result = cache.report().clone();
            result
                .as_object_mut()
                .expect("timing analysis")
                .remove("scenarios");
            return Ok(result);
        }
        cache.unaffected(analysis.circuit, analysis.wiring)?
    } else {
        BTreeMap::new()
    };
    analysis.propagate()?;
    let paths = analysis.endpoints(constraints, saved)?;
    let routes = &analysis.wiring.routes;
    let arcs = analysis.arcs;
    let mut classes = BTreeMap::new();
    for path in &paths {
        *classes.entry(path.class).or_insert(0usize) += 1;
    }
    let coverage = json!({
        "routes":routes.len(),"missing_routes":routes.iter().filter(|r|r.delay_ps.is_none()).count(),
        "covered_steps":routes.iter().map(|r|r.covered.len()).sum::<usize>(),
        "arcs":arcs.len(),"missing_arcs":arcs.iter().filter(|a|a.delay_ps.is_none()).count(),
        "paths":paths.len(),"missing_paths":paths.iter().filter(|p|p.delay_ps.is_none()).count(),
        "negative_slack":paths.iter().filter(|p|p.status=="negative_slack").count(),
        "unconstrained":paths.iter().filter(|p|p.status=="unconstrained").count(),
        "classes":classes,
    });
    Ok(json!({
        "format":"xumi-routed-setup-v1","source":(!model.source.is_empty()).then_some(&model.source),
        "signoff":"not_verified","hold":"not_run","clock_skew":"not_run","reference":"ideal_clock",
        "coverage":coverage,"routes":routes,"arcs":arcs,"paths":paths,
    }))
}
