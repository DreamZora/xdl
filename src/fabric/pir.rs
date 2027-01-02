//! Solver-independent physical implementation. A proposed route is not an
//! encoding input. Only the checks against the original problem can turn it
//! into one. Indices are local to the borrowed device and circuit.
pub mod incremental;
mod selection;
use super::{
    description::Description, encode, joint::Decisions, pnr, profile::Profile, synth, timing,
    Circuit, Device, Graph, Layout, PinMap, Wire,
};
use crate::{ir::Design, timing::TimingIr};
use serde_json::Value;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, serde::Serialize, serde::Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Algorithm {
    Negotiated,
    Branch { threads: usize },
}

pub struct Synthesis<'a> {
    pub design: &'a Design,
    pub timing: &'a TimingIr,
}

pub struct Fabric<'a> {
    pub device: &'a Device,
    pub graph: &'a Graph,
    pub(super) incoming: pnr::Incoming<'a>,
    resident: bool,
    declarations: Option<&'a Value>,
}

impl<'a> Fabric<'a> {
    pub fn new(device: &'a Device, graph: &'a Graph) -> Self {
        Self {
            device,
            graph,
            incoming: pnr::Incoming::new(graph),
            resident: false,
            declarations: None,
        }
    }

    /// Keep the graph, resource contracts and timing declarations together.
    /// Bare device/graph pairs cannot carry a named package's obligations.
    pub fn from_description(desc: &'a Description) -> Self {
        let mut fabric = Self::new(&desc.device, &desc.graph);
        if !desc.bindings.is_null() {
            fabric.declarations = Some(&desc.bindings);
        }
        fabric
    }

    /// Bind the complete board exclusion set to the original switch names.
    /// Each request shares the immutable adjacency, never a prior mask.
    pub fn with_disabled_switches(&self, names: &[String]) -> Result<Self, String> {
        #[derive(serde::Deserialize)]
        struct Binding {
            from: Wire,
            index: usize,
        }
        let mut disabled = BTreeMap::new();
        if !names.is_empty() {
            let switches = self
                .declarations
                .and_then(|data| data["switches"].as_array())
                .ok_or("disabled_switches requires named device data")?;
            let mut pending = std::collections::BTreeSet::new();
            for name in names {
                if !pending.insert(name.as_str()) {
                    return Err(format!("disabled_switches: duplicate switch {name:?}"));
                }
            }
            for record in switches {
                // The description compiler checks uniqueness before indexing.
                let name = record["name"].as_str().ok_or("missing switch name")?;
                if pending.remove(name) {
                    let Binding { from, index } = serde::Deserialize::deserialize(record)
                        .map_err(|e| format!("disabled_switches: invalid binding {name:?}: {e}"))?;
                    if self
                        .graph
                        .edges
                        .get(from as usize)
                        .is_none_or(|row| index >= row.len())
                    {
                        return Err(format!("disabled_switches: unknown edge for {name:?}"));
                    }
                    disabled.insert((from, index), name);
                    if pending.is_empty() {
                        break;
                    }
                }
            }
            if let Some(name) = pending.first() {
                return Err(format!("disabled_switches: unknown switch {name:?}"));
            }
        }
        Ok(Self {
            incoming: self.incoming.with_disabled(disabled),
            ..*self
        })
    }

    /// Configuration replay must check the same index and exclusions as routing.
    pub fn incoming(&self) -> &pnr::Incoming<'a> {
        &self.incoming
    }

    fn check_bindings(&self, bindings: &Value) -> Result<(), String> {
        let Some(original) = self.declarations else {
            if self.device.schema == 2 && self.device.switches_sha256.is_empty() {
                return Err(
                    "named device requires Fabric::from_description and original bindings".into(),
                );
            }
            return if bindings.is_null() {
                Ok(())
            } else {
                Err("unexpected named bindings on compact device".into())
            };
        };
        if std::ptr::eq(original, bindings) {
            return Ok(());
        }
        // A board may add only its clock plan and hard-interface selections.
        // It cannot replace device capacities, arc tables or any site records.
        let fixed = |key: &str| !matches!(key, "clock_plan" | "interface_bindings");
        let declared = original
            .as_object()
            .ok_or("expected named device bindings")?;
        let proposed = bindings
            .as_object()
            .ok_or("missing original device bindings")?;
        if declared
            .iter()
            .any(|(k, v)| fixed(k) && proposed.get(k) != Some(v))
            || proposed
                .keys()
                .any(|k| fixed(k) && !declared.contains_key(k))
        {
            return Err("bindings differ from the indexed device description".into());
        }
        Ok(())
    }

    /// Retain transfer dependencies only for a live, device-pinned session.
    pub fn for_session(mut self) -> Self {
        self.resident = true;
        self
    }
}

/// Pin constraints are an input, not an answer inferred from the placement.
pub struct Mapping<'a> {
    pub circuit: &'a Circuit,
    pub pins: &'a PinMap,
    pub fabric: &'a Fabric<'a>,
}

pub trait Solver {
    fn propose(&self, problem: &Mapping<'_>, seed: u64) -> Result<Layout, String>;
}

pub struct Negotiated;

impl Solver for Negotiated {
    fn propose(&self, problem: &Mapping<'_>, seed: u64) -> Result<Layout, String> {
        let fabric = problem.fabric;
        pnr::place_route_indexed(
            problem.circuit,
            fabric.device,
            fabric.graph,
            problem.pins,
            seed,
            &fabric.incoming,
        )
    }
}

pub struct Physical<'a> {
    problem: Mapping<'a>,
    layout: Layout,
}

impl<'a> Mapping<'a> {
    pub fn solve(self, solver: &impl Solver, seed: u64) -> Result<Physical<'a>, String> {
        let layout = solver.propose(&self, seed)?;
        Ok(Physical {
            problem: self,
            layout,
        })
    }
}

/// Keep the placement and directed edge identities as provenance instead of
/// allocating a second owner array for every bit of a large device.
pub struct Configuration<'a> {
    physical: Physical<'a>,
    bits: std::sync::Arc<super::configure::Packed>,
}

impl<'a> Physical<'a> {
    /// A compact graph carries no independent board clock plan. Named
    /// proposals must be checked against the selected timing constraints.
    pub fn verify(self) -> Result<Configuration<'a>, String> {
        self.problem.fabric.check_bindings(&Value::Null)?;
        self.configure()
    }

    pub fn verify_with(
        self,
        bindings: &Value,
        timing: &TimingIr,
    ) -> Result<Configuration<'a>, String> {
        let checks = Checks::new(self.problem.fabric, bindings)?;
        let (verified, _, _) = checks.check(self.problem, self.layout, timing)?;
        Ok(verified)
    }

    fn configure(self) -> Result<Configuration<'a>, String> {
        let p = &self.problem;
        let fabric = p.fabric;
        let bits = fabric.device.configure_packed(
            fabric.graph,
            p.circuit,
            p.pins,
            &self.layout,
            &fabric.incoming,
        )?;
        Ok(Configuration {
            physical: self,
            bits: std::sync::Arc::new(bits),
        })
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum Origin {
    Site(usize),
    Parameter { site: usize, row: usize },
    Switch { from: Wire, index: usize },
    Default,
}

impl Configuration<'_> {
    pub fn origin(&self, bit: u32) -> Result<Vec<Origin>, String> {
        let fabric = self.physical.problem.fabric;
        if bit >= fabric.device.bits {
            return Err(format!("unknown configuration bit {bit}"));
        }
        let touches = |writes: &[u32]| writes.iter().any(|w| w >> 1 == bit);
        let mut owners = Vec::new();
        for &site in &self.physical.layout.sites {
            let s = &fabric.device.sites[site];
            if touches(&s.writes) {
                owners.push(Origin::Site(site));
            }
            for (row, writes) in s.params.iter().enumerate() {
                if touches(writes) {
                    owners.push(Origin::Parameter { site, row });
                }
            }
        }
        for &(from, index) in self.physical.layout.routes.values().flatten() {
            let edge = fabric.graph.edges[from as usize][index];
            if touches(fabric.graph.settings(edge)) {
                owners.push(Origin::Switch { from, index });
            }
        }
        if owners.is_empty() {
            owners.push(Origin::Default);
        }
        Ok(owners)
    }

    pub fn encode(&self) -> Result<Vec<u8>, String> {
        encode::encode_packed(&self.bits, &self.physical.problem.fabric.device.recipe)
    }

    fn transmit(&self, prior: Option<&encode::FrameCache>) -> Result<Transfer, String> {
        let fabric = self.physical.problem.fabric;
        if fabric.resident {
            let (image, cache, report) =
                encode::transfer_packed(&self.bits, &fabric.device.recipe, prior)?;
            Ok(Transfer {
                image,
                frames: Some(cache),
                report,
            })
        } else {
            Ok(Transfer {
                image: self.encode()?,
                frames: None,
                report: Value::Null,
            })
        }
    }

    pub fn layout(&self) -> &Layout {
        &self.physical.layout
    }
}

struct Transfer {
    image: Vec<u8>,
    frames: Option<encode::FrameCache>,
    report: Value,
}

pub struct Delivery {
    pub circuit: Circuit,
    pub layout: Layout,
    pub analysis: Value,
    pub image: Vec<u8>,
    pub mapping: String,
    pub optimization: Value,
    pub router: Option<Value>,
    pub transfer: Value,
    frames: Option<encode::FrameCache>,
    ranked: Option<selection::Covers>,
}

// All fresh, repaired and restored proposals cross the same boundary. Neither
// the selected algorithm nor a cached report is evidence of feasibility.
type Checked<'a> = (Configuration<'a>, Value, BTreeMap<String, u64>);

struct Checks<'a> {
    bindings: &'a Value,
    rules: Option<Decisions<'a>>,
    timing: std::cell::OnceCell<Result<timing::Prepared<'a>, String>>,
}

impl<'a> Checks<'a> {
    fn new(fabric: &Fabric<'a>, bindings: &'a Value) -> Result<Self, String> {
        fabric.check_bindings(bindings)?;
        let rules = if bindings.is_null() {
            None
        } else {
            Some(Decisions::new(fabric.device, fabric.graph, bindings)?)
        };
        Ok(Self {
            bindings,
            rules,
            timing: std::cell::OnceCell::new(),
        })
    }

    fn prepared(&self) -> Result<&timing::Prepared<'a>, String> {
        self.timing
            .get_or_init(|| timing::Prepared::read(self.bindings))
            .as_ref()
            .map_err(Clone::clone)
    }

    fn physical<'p>(
        &self,
        problem: Mapping<'p>,
        layout: Layout,
    ) -> Result<(Configuration<'p>, BTreeMap<String, u64>), String> {
        let checked = Physical { problem, layout }.configure()?;
        let p = &checked.physical.problem;
        let device = p.fabric.device;
        super::interface::verify(device, self.bindings, p.circuit, checked.layout())?;
        let mut occupied = match &self.rules {
            Some(rules) => rules.verify_packed(p.circuit, checked.layout(), &checked.bits)?,
            None => BTreeMap::new(),
        };
        if occupied.is_empty() {
            let units = checked
                .layout()
                .sites
                .iter()
                .map(|&i| &device.sites[i])
                .filter(|s| s.pad.is_none())
                .map(|s| s.resources.len() as u64)
                .sum();
            occupied.insert("core".into(), units);
        }
        Ok((checked, occupied))
    }

    fn check<'p>(
        &self,
        problem: Mapping<'p>,
        layout: Layout,
        constraints: &TimingIr,
    ) -> Result<Checked<'p>, String> {
        let (checked, occupied) = self.physical(problem, layout)?;
        let p = &checked.physical.problem;
        let analysis = if self.rules.is_some() {
            self.prepared()?.analyze(
                p.fabric.device,
                p.fabric.graph,
                p.circuit,
                checked.layout(),
                constraints,
            )?
        } else {
            timing::analyze(
                p.fabric.device,
                p.fabric.graph,
                p.circuit,
                checked.layout(),
                constraints,
            )?
        };
        Ok((checked, analysis, occupied))
    }
}

impl Synthesis<'_> {
    pub fn run(
        &self,
        desc: &Description,
        pins: &PinMap,
        seed: u64,
        profile: Option<Profile>,
    ) -> Result<Delivery, String> {
        self.run_with(desc, pins, seed, profile, None)
    }

    pub fn run_with(
        &self,
        desc: &Description,
        pins: &PinMap,
        seed: u64,
        profile: Option<Profile>,
        solver: Option<Algorithm>,
    ) -> Result<Delivery, String> {
        let fabric = Fabric::from_description(desc);
        self.run_indexed(&fabric, &desc.bindings, pins, seed, profile, solver)
    }

    pub fn run_indexed(
        &self,
        fabric: &Fabric<'_>,
        bindings: &Value,
        pins: &PinMap,
        seed: u64,
        profile: Option<Profile>,
        solver: Option<Algorithm>,
    ) -> Result<Delivery, String> {
        if fabric.device.schema == 1 && profile.is_none() && solver.is_none() {
            fabric.check_bindings(bindings)?;
            return self.legacy(fabric, pins, seed);
        }
        selection::choose(self, fabric, bindings, pins, seed, profile, solver)
            .map_err(|e| format!("E_IMPLEMENT: {e}"))
    }

    pub fn implement(
        &self,
        target: &Device,
        graph: &Graph,
        pins: &PinMap,
        seed: u64,
    ) -> Result<Delivery, String> {
        self.run_indexed(
            &Fabric::new(target, graph),
            &Value::Null,
            pins,
            seed,
            None,
            None,
        )
    }

    fn legacy(&self, fabric: &Fabric<'_>, pins: &PinMap, seed: u64) -> Result<Delivery, String> {
        let target = fabric.device;
        let graph = fabric.graph;
        let circuit = synth::synthesize(self.design, target)
            .map_err(|e| format!("E_IMPLEMENT: synthesis: {e}"))?;
        let mapping = Mapping {
            circuit: &circuit,
            fabric,
            pins,
        };
        let physical = mapping
            .solve(&Negotiated, seed)
            .map_err(|e| format!("E_IMPLEMENT: placement/routing: {e}"))?;
        let checked = physical
            .verify()
            .map_err(|e| format!("E_IMPLEMENT: configuration: {e}"))?;
        let analysis = timing::analyze(target, graph, &circuit, checked.layout(), self.timing)
            .map_err(|e| format!("E_IMPLEMENT: routed timing: {e}"))?;
        let transfer = checked
            .transmit(None)
            .map_err(|e| format!("E_DEVICE_DATA: encoding: {e}"))?;
        let layout = checked.physical.layout;
        Ok(Delivery {
            circuit,
            layout,
            analysis,
            image: transfer.image,
            frames: transfer.frames,
            transfer: transfer.report,
            mapping: "legacy".into(),
            ranked: None,
            optimization: Value::Null,
            router: None,
        })
    }
}
