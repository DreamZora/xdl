//! A dynamic input is a second live driver up to its own controller terminal.
//! Its fixed route must already be enabled by the same image as the design.
use super::{Backup, Bindings, Device, Network, Routes};
use crate::fabric::{joint::Decisions, Cell, Circuit, Layout, Net, PinMap, Wire};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

type Hop = (Wire, usize);

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Input {
    pub site: String,
    pub terminal: String,
    pub switches: Vec<String>,
}

pub(super) struct Path {
    pub site: usize,
    pub root: Wire,
    hops: Vec<Hop>,
}

impl Input {
    pub(super) fn resolve(
        &self,
        pad: &str,
        device: &Device,
        bindings: &Bindings,
        raw: &Value,
    ) -> Result<Path, String> {
        let (site, physical) = device
            .sites
            .iter()
            .enumerate()
            .find(|(_, s)| s.name == self.site)
            .ok_or_else(|| format!("{pad}: unknown alternate site {}", self.site))?;
        if physical.kind != "clock"
            || physical.pad.as_deref() != Some(pad)
            || physical.resources.is_empty()
        {
            return Err(format!(
                "{pad}: alternate site {} needs a matching clock pad and resources",
                self.site
            ));
        }
        let root = *physical
            .pins
            .get("O")
            .ok_or("missing alternate source pin")?;
        let terminal = raw["wires"]
            .as_array()
            .and_then(|w| w.iter().position(|s| s == &self.terminal))
            .ok_or_else(|| format!("{pad}: unknown controller terminal {}", self.terminal))?
            as Wire;
        let mut cursor = root;
        let mut seen = BTreeSet::from([root]);
        let mut hops = Vec::new();
        for id in &self.switches {
            let switch = bindings
                .switches
                .iter()
                .find(|s| s.name == *id)
                .ok_or_else(|| format!("{pad}: unknown alternate switch {id}"))?;
            if cursor != switch.from || !seen.insert(switch.to) {
                return Err(format!(
                    "{pad}: disconnected or cyclic alternate route at {id}"
                ));
            }
            cursor = switch.to;
            hops.push((switch.from, switch.index));
        }
        if hops.is_empty() || cursor != terminal {
            return Err(format!(
                "{pad}: missing alternate connection to {}",
                self.terminal
            ));
        }
        Ok(Path { site, root, hops })
    }
}

impl Path {
    pub(super) fn segments<'a>(
        &self,
        input: &'a Input,
        routes: &Routes<'_>,
    ) -> Result<Vec<(&'a str, bool)>, String> {
        let mut result = Vec::new();
        let mut inverted = false;
        for (&(wire, id), name) in self.hops.iter().zip(&input.switches) {
            let edge = routes
                .graph
                .edges
                .get(wire as usize)
                .and_then(|row| row.get(id))
                .ok_or_else(|| format!("missing alternate edge {name}"))?;
            inverted ^= edge.invert;
            result.push((name.as_str(), edge.invert));
        }
        if inverted {
            return Err(format!(
                "inverted alternate reference at {}",
                input.terminal
            ));
        }
        Ok(result)
    }
}

#[derive(Default)]
pub(super) struct Reservations<'a> {
    pub alternatives: BTreeMap<usize, Vec<Backup<'a>>>,
    roots: BTreeMap<usize, Net>,
    paths: BTreeMap<Net, BTreeSet<Hop>>,
}

fn pins(circuit: &Circuit, device: &Device, layout: &Layout) -> PinMap {
    circuit
        .cells
        .iter()
        .zip(&layout.sites)
        .filter_map(|(cell, &id)| Some((cell.name.clone(), device.sites[id].pad.clone()?)))
        .collect()
}

impl<'a> Reservations<'a> {
    fn reserve(&mut self, layout: &Layout, path: &Path) -> Result<Net, String> {
        let next = layout
            .routes
            .keys()
            .next_back()
            .copied()
            .unwrap_or_default()
            .checked_add(1)
            .and_then(|id| id.checked_add(self.roots.len()))
            .ok_or("alternate source net index overflow")?;
        let net = *self.roots.entry(path.site).or_insert(next);
        self.paths
            .entry(net)
            .or_default()
            .extend(path.hops.iter().copied());
        Ok(net)
    }

    pub(super) fn connect(
        &mut self,
        input: &'a Input,
        reference: &str,
        outputs: &BTreeMap<&str, &str>,
        inputs: &Routes<'a>,
        network: &'a Network,
        occupancy: &mut BTreeMap<&'a String, BTreeSet<Net>>,
    ) -> Result<Value, String> {
        let path = input.resolve(reference, inputs.device, inputs.bindings, inputs.raw)?;
        let prefix = path.segments(input, inputs)?;
        let net = self.reserve(inputs.layout, &path)?;
        let mode = &inputs.bindings.sites[path.site].mode;
        let output = inputs.bindings.modes[mode].physical("O");
        for (id, branch) in inputs.paths.iter().enumerate() {
            let Some(at) = branch.iter().position(|(k, _)| outputs.contains_key(*k)) else {
                continue;
            };
            let route = &inputs.wiring.routes[id];
            let sink = &inputs.bindings.sites[inputs.layout.sites[route.to]];
            let suffix = &branch[at..];
            if suffix
                .iter()
                .fold(false, |inverted, (_, invert)| inverted ^ *invert)
            {
                return Err(format!(
                    "{reference}: alternate input reverses the received clock"
                ));
            }
            for (label, track) in &network.tracks {
                let upstream = input.switches.iter().any(|s| track.switches.contains(s));
                let downstream = suffix
                    .iter()
                    .any(|(s, _)| track.switches.iter().any(|p| p == *s));
                if upstream || downstream {
                    track.check(label, sink, network.banks.get(reference))?;
                }
                if upstream {
                    let nets = occupancy.entry(label).or_default();
                    nets.insert(net);
                    if nets.len() > track.capacity {
                        return Err(format!(
                            "{label}: clock track capacity {} exceeded",
                            track.capacity
                        ));
                    }
                }
            }
            let switches = prefix.iter().chain(suffix).copied().collect();
            self.alternatives.entry(id).or_default().push(Backup {
                mode,
                output,
                switches,
            });
        }
        Ok(
            json!({"site":input.site,"terminal":input.terminal,"root":path.root,
            "switches":input.switches,"net":net}),
        )
    }

    /// Extend only the verification view. Re-run the physical checker to
    /// reject collisions and the claims checker to include energized branches.
    pub fn verify(&self, inputs: &Routes<'_>, report: &mut Value) -> Result<(), String> {
        if self.roots.is_empty() {
            return Ok(());
        }
        let device = inputs.device;
        let graph = inputs.graph;
        let mut circuit = inputs.circuit.clone();
        let mut layout = inputs.layout.clone();
        let mut pads = pins(&circuit, device, &layout);
        let original = device.configure(graph, &circuit, &pads, &layout)?;
        let mut roots = Vec::new();
        for (&site, &net) in &self.roots {
            let physical = &device.sites[site];
            let pad = physical.pad.as_ref().unwrap();
            let name = format!("$clock_input_{site}");
            if pads.insert(name.clone(), pad.clone()).is_some() {
                return Err(format!("ambiguous alternate input {pad}"));
            }
            roots.push(physical.pins["O"]);
            circuit.cells.push(Cell {
                name,
                kind: physical.kind.clone(),
                outputs: [("O".into(), net)].into(),
                ..Cell::default()
            });
            layout.sites.push(site);
            layout
                .routes
                .insert(net, self.paths[&net].iter().copied().collect());
        }
        let expanded = device.configure(graph, &circuit, &pads, &layout)?;
        if let Some(bit) = expanded.iter().zip(&original).position(|(a, b)| a != b) {
            return Err(format!(
                "alternate input requires configuration bit {bit} not present in the image"
            ));
        }
        let occupied =
            Decisions::new(device, graph, inputs.raw)?.verify_bits(&circuit, &layout, &original)?;
        report["backup_roots"] = json!(roots);
        report["occupied"] = json!(occupied);
        Ok(())
    }
}
