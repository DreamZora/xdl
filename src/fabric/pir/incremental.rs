//! Retain a proposal, never an authorization to encode. The current source
//! owns the concrete cells, parameters and net IDs, including after restart.
use super::{selection, Algorithm, Checks, Delivery, Fabric, Mapping, Synthesis};
use crate::fabric::{
    encode::FrameCache,
    pnr::BranchRouter,
    timing::{self, TimingCache},
    Circuit, Layout, Net, PinMap, Wire, Write,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::BTreeMap;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proposal {
    mapping: String,
    #[serde(deserialize_with = "crate::fabric::unique_pins")]
    cells: BTreeMap<String, Placed>,
    #[serde(skip)]
    frames: Option<FrameCache>,
    #[serde(skip)]
    timing: Option<TimingCache>,
}

// A net's key is its driving cell and formal output. A cell's inputs refer to
// those keys rather than net numbers from a previous optimization pass.
type Endpoint = (String, String);

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Placed {
    kind: String,
    params: Vec<u8>,
    site: String,
    index: usize,
    #[serde(deserialize_with = "crate::fabric::unique_pins")]
    inputs: BTreeMap<String, Endpoint>,
    #[serde(deserialize_with = "crate::fabric::unique_pins")]
    outputs: BTreeMap<String, Vec<Switch>>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Switch {
    from: Wire,
    index: usize,
    to: Wire,
    invert: bool,
    delay_ps: u32,
    writes: Vec<Write>,
}

impl Switch {
    fn bind(&self, fabric: &Fabric<'_>) -> Result<(Wire, usize), String> {
        let graph = fabric.graph;
        if let Some(&edge) = graph
            .edges
            .get(self.from as usize)
            .and_then(|row| row.get(self.index))
        {
            if edge.to == self.to
                && edge.invert == self.invert
                && edge.delay_ps == self.delay_ps
                && graph.settings(edge) == self.writes
            {
                return Ok((self.from, self.index));
            }
        }
        Err(format!("stale switch {} -> {}", self.from, self.to))
    }
}

fn drivers(circuit: &Circuit) -> BTreeMap<Net, Endpoint> {
    let mut names = BTreeMap::new();
    for cell in &circuit.cells {
        for (pin, &net) in &cell.outputs {
            names.insert(net, (cell.name.clone(), pin.clone()));
        }
    }
    names
}

impl Proposal {
    /// The CLI calls this only on a delivery that passed the shared checker.
    pub fn capture(fabric: &Fabric<'_>, delivery: &mut Delivery) -> Result<Self, String> {
        let circuit = &delivery.circuit;
        let layout = &delivery.layout;
        let graph = fabric.graph;
        let drivers = drivers(circuit);
        let mut cells = BTreeMap::new();
        for (cell, &index) in circuit.cells.iter().zip(&layout.sites) {
            let mut outputs = BTreeMap::new();
            for (pin, net) in &cell.outputs {
                let path = layout.routes[net]
                    .iter()
                    .map(|&(from, index)| {
                        let edge = graph.edges[from as usize][index];
                        Switch {
                            from,
                            index,
                            to: edge.to,
                            invert: edge.invert,
                            delay_ps: edge.delay_ps,
                            writes: graph.settings(edge).to_vec(),
                        }
                    })
                    .collect();
                outputs.insert(pin.clone(), path);
            }
            let placed = Placed {
                kind: cell.kind.clone(),
                params: cell.params.clone(),
                site: fabric.device.sites[index].name.clone(),
                index,
                inputs: cell
                    .inputs
                    .iter()
                    .map(|(pin, net)| (pin.clone(), drivers[net].clone()))
                    .collect(),
                outputs,
            };
            if cells.insert(cell.name.clone(), placed).is_some() {
                return Err(format!("ambiguous cell identity {}", cell.name));
            }
        }
        Ok(Self {
            mapping: delivery.mapping.clone(),
            frames: delivery.frames.take(),
            timing: fabric
                .resident
                .then(|| TimingCache::capture(circuit, layout, &delivery.analysis)),
            cells,
        })
    }

    /// Only let an in-memory, checked tree enter the branch repair workspace.
    /// Deserialized trees always go straight to the independent verifier.
    pub fn reconsider(
        &self,
        view: &Synthesis<'_>,
        fabric: &Fabric<'_>,
        bindings: &Value,
        pins: &PinMap,
        repair: Option<(Algorithm, u64)>,
    ) -> Result<Option<(Delivery, Value)>, String> {
        let checks = Checks::new(fabric, bindings)?;
        let candidates = selection::alternatives(
            view,
            fabric,
            pins,
            &mut Vec::new(),
            self.mapping.contains("-arrival").then_some(bindings),
        )?;
        let Some(circuit) = candidates.into_iter().find_map(|(name, circuit)| {
            if self.mapping == name {
                Some(circuit)
            } else if self.mapping.strip_suffix("-replicated") == Some(name.as_str()) {
                selection::replicate(&circuit)
            } else {
                None
            }
        }) else {
            return Ok(None);
        };
        if circuit.cells.len() != self.cells.len() {
            return Ok(None);
        }
        let drivers = drivers(&circuit);
        let mut sites = Vec::new();
        let mut routes = BTreeMap::new();
        let mut changed = BTreeMap::new();
        let mut rewired = Vec::new();
        for cell in &circuit.cells {
            let Some(old) = self.cells.get(&cell.name) else {
                return Ok(None);
            };
            if old.kind != cell.kind
                || old.params.len() != cell.params.len()
                || !old.inputs.keys().eq(cell.inputs.keys())
                || !old.outputs.keys().eq(cell.outputs.keys())
            {
                return Ok(None);
            }
            let site = fabric
                .device
                .sites
                .get(old.index)
                .filter(|s| s.name == old.site && s.kind == cell.kind)
                .ok_or_else(|| format!("stale site for {}", cell.name))?;
            sites.push(old.index);
            let delta = old
                .params
                .iter()
                .zip(&cell.params)
                .filter(|(a, b)| a != b)
                .count();
            if delta > 0 {
                changed.insert(site.name.as_str(), delta);
            }
            for (pin, net) in &cell.inputs {
                if old.inputs[pin] != drivers[net] {
                    rewired.push(format!("{}.{pin}", cell.name));
                }
            }
            for (pin, &net) in &cell.outputs {
                let hops = old.outputs[pin]
                    .iter()
                    .map(|edge| edge.bind(fabric))
                    .collect::<Result<_, _>>()?;
                routes.insert(net, hops);
            }
        }

        let problem = Mapping {
            circuit: &circuit,
            pins,
            fabric,
        };
        let mut layout = Layout { sites, routes };
        let mut router = None;
        if !rewired.is_empty() {
            let Some((Algorithm::Branch { threads }, seed)) = repair else {
                return Ok(None);
            };
            let (repaired, stats) = BranchRouter { threads }.repair(&problem, &layout, seed)?;
            layout = repaired;
            router = Some(json!(stats));
        }
        let (checked, _) = checks.physical(problem, layout)?;
        let (analysis, work) = timing::analyze_incremental(
            fabric.device,
            fabric.graph,
            &circuit,
            checked.layout(),
            view.timing,
            bindings,
            self.timing.as_ref(),
        )?;
        let transfer = checked.transmit(self.frames.as_ref())?;
        let layout = checked.physical.layout;
        let reuse = json!({
            "action": if router.is_some() { "repair" } else { "reuse" },
            "reused_sites": layout.sites.len(),
            "reused_edges": router.as_ref().map_or_else(
                || json!(layout.routes.values().map(Vec::len).sum::<usize>()),
                |stats| stats["reused_edges"].clone()),
            "timing": work,
            "changed_parameter_bits": changed,
            "rewired_sinks": rewired,
        });
        let delivery = Delivery {
            circuit,
            layout,
            analysis,
            image: transfer.image,
            frames: transfer.frames,
            transfer: transfer.report,
            mapping: self.mapping.clone(),
            optimization: Value::Null,
            router,
        };
        Ok(Some((delivery, reuse)))
    }
}
