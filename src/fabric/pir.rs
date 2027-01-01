//! Solver-independent physical implementation. A proposed route is not an
//! encoding input. Only the checks against the original problem can turn it
//! into one. Indices are local to the borrowed device and circuit.
mod selection;
use super::{
    description::Description, encode, pnr, profile::Profile, synth, timing, Circuit, Device, Graph,
    Layout, PinMap, Wire,
};
use crate::{ir::Design, timing::TimingIr};
use serde_json::Value;

pub struct Synthesis<'a> {
    pub design: &'a Design,
    pub timing: &'a TimingIr,
}

pub struct Fabric<'a> {
    pub device: &'a Device,
    pub graph: &'a Graph,
    pub(super) incoming: pnr::Incoming<'a>,
}

impl<'a> Fabric<'a> {
    pub fn new(device: &'a Device, graph: &'a Graph) -> Self {
        Self {
            device,
            graph,
            incoming: pnr::Incoming::new(graph),
        }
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
    bits: Vec<u8>,
}

impl<'a> Physical<'a> {
    pub fn verify(self) -> Result<Configuration<'a>, String> {
        let p = &self.problem;
        let fabric = p.fabric;
        let bits = fabric.device.configure_indexed(
            fabric.graph,
            p.circuit,
            p.pins,
            &self.layout,
            &fabric.incoming,
        )?;
        Ok(Configuration {
            physical: self,
            bits,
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
        encode::encode(&self.bits, &self.physical.problem.fabric.device.recipe)
    }

    pub fn layout(&self) -> &Layout {
        &self.physical.layout
    }
}

pub struct Delivery {
    pub circuit: Circuit,
    pub layout: Layout,
    pub analysis: Value,
    pub image: Vec<u8>,
    pub mapping: String,
    pub optimization: Value,
}

impl Synthesis<'_> {
    pub fn run(
        &self,
        desc: &Description,
        pins: &PinMap,
        seed: u64,
        profile: Option<Profile>,
    ) -> Result<Delivery, String> {
        if desc.device.schema == 1 && profile.is_none() {
            return self.implement(&desc.device, &desc.graph, pins, seed);
        }
        selection::choose(self, desc, pins, seed, profile).map_err(|e| format!("E_IMPLEMENT: {e}"))
    }

    pub fn implement(
        &self,
        target: &Device,
        graph: &Graph,
        pins: &PinMap,
        seed: u64,
    ) -> Result<Delivery, String> {
        let circuit = synth::synthesize(self.design, target)
            .map_err(|e| format!("E_IMPLEMENT: synthesis: {e}"))?;
        let fabric = Fabric::new(target, graph);
        let mapping = Mapping {
            circuit: &circuit,
            fabric: &fabric,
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
        let image = checked
            .encode()
            .map_err(|e| format!("E_DEVICE_DATA: encoding: {e}"))?;
        let layout = checked.physical.layout;
        Ok(Delivery {
            circuit,
            layout,
            analysis,
            image,
            mapping: "legacy".into(),
            optimization: Value::Null,
        })
    }
}
