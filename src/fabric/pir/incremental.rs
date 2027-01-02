//! Retain a proposal, never an authorization to encode. The current source
//! owns the concrete cells, parameters and net IDs, including after restart.
use super::{selection, Algorithm, Checks, Delivery, Fabric, Mapping, Synthesis};
use crate::fabric::{
    anonymous_cut,
    encode::FrameCache,
    pnr::BranchRouter,
    profile::Profile,
    timing::{self, TimingCache},
    Circuit, Layout, Net, PinMap, Wire, Write,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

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
    #[serde(skip)]
    ranked: Option<selection::Covers>,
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

enum Rebind {
    Current(Option<(Algorithm, u64)>),
    ParameterEdit,
}

impl Proposal {
    // A checkpoint has no ordered circuit. Start at every named consumer and
    // follow each formal input backwards. A shared cone must agree at every
    // load; never choose between lookalike gates or guess a state identity.
    fn cut_renames<'a>(&'a self, circuit: &'a Circuit) -> Option<BTreeMap<&'a str, &'a str>> {
        let mut drivers = BTreeMap::new();
        let mut pending = Vec::new();
        for cell in &circuit.cells {
            for (pin, net) in &cell.outputs {
                drivers.insert(*net, (cell, pin));
            }
            if !anonymous_cut(&cell.kind, &cell.name) {
                pending.push((cell, cell.name.as_str()));
            }
        }
        let mut names = BTreeMap::new();
        let mut used = BTreeSet::new();
        while let Some((cell, name)) = pending.pop() {
            if let Some(other) = names.insert(cell.name.as_str(), name) {
                if other != name {
                    return None;
                }
                continue;
            }
            let old = self.cells.get(name)?;
            if !used.insert(name)
                || cell.kind != old.kind
                || !old.inputs.keys().eq(cell.inputs.keys())
                || (cell.name != name
                    && !(anonymous_cut(&cell.kind, &cell.name) && anonymous_cut(&old.kind, name)))
            {
                return None;
            }
            for (pin, net) in &cell.inputs {
                let (driver, output) = drivers[net];
                let (prior, port) = &old.inputs[pin];
                if output != port {
                    return None;
                }
                pending.push((driver, prior.as_str()));
            }
        }
        if names.len() != circuit.cells.len() {
            return None;
        }
        names.retain(|current, prior| *current != *prior);
        Some(names)
    }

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
            ranked: delivery.ranked.take(),
            timing: fabric
                .resident
                .then(|| TimingCache::capture(circuit, layout, &delivery.analysis)),
            cells,
        })
    }

    /// The caller must have checked the pinned device, board, clock, solver
    /// and profile identity against this resident proposal. On a miss, the
    /// exact candidates that failed comparison go straight into search.
    /// Only a rechecked hit returns reuse evidence for the prior ranking.
    pub fn rerank(
        &self,
        view: &Synthesis<'_>,
        fabric: &Fabric<'_>,
        bindings: &Value,
        pins: &PinMap,
        profile: Profile,
        search: (u64, Option<Algorithm>),
    ) -> Result<(Delivery, Option<Value>), String> {
        let checks = Checks::new(fabric, bindings)?;
        let mut candidates = selection::alternatives(view, fabric, pins, Some(bindings))?;
        if self.ranked.as_ref() == Some(&candidates) {
            if let Some((mut delivery, work)) = self.rebind(
                view,
                fabric,
                &checks,
                pins,
                Rebind::Current(None),
                &mut candidates.direct,
            )? {
                delivery.ranked = Some(candidates);
                return Ok((delivery, Some(work)));
            }
        }
        let delivery = selection::search(
            view,
            fabric,
            &checks,
            pins,
            search,
            Some(profile),
            candidates,
        )?;
        Ok((delivery, None))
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
        self.reconsider_with(view, fabric, bindings, pins, Rebind::Current(repair))
    }

    /// Resume an unranked checkpoint after changing only design parameters.
    /// For the original design, use reconsider to require exact endpoint names.
    pub fn resume_parameters(
        &self,
        view: &Synthesis<'_>,
        fabric: &Fabric<'_>,
        bindings: &Value,
        pins: &PinMap,
    ) -> Result<Option<(Delivery, Value)>, String> {
        self.reconsider_with(view, fabric, bindings, pins, Rebind::ParameterEdit)
    }

    fn reconsider_with(
        &self,
        view: &Synthesis<'_>,
        fabric: &Fabric<'_>,
        bindings: &Value,
        pins: &PinMap,
        mode: Rebind,
    ) -> Result<Option<(Delivery, Value)>, String> {
        let checks = Checks::new(fabric, bindings)?;
        let timed = self.ranked.is_some() || self.mapping.contains("-arrival");
        let mut candidates =
            selection::alternatives(view, fabric, pins, timed.then_some(bindings))?;
        if !timed && self.mapping.contains("-reachable") {
            candidates.include_reachable(fabric, pins);
        }
        if self
            .ranked
            .as_ref()
            .is_some_and(|prior| prior != &candidates)
        {
            return Ok(None);
        }
        let mut outcome = self.rebind(view, fabric, &checks, pins, mode, &mut candidates.direct)?;
        if let Some((delivery, _)) = &mut outcome {
            delivery.ranked = self.ranked.is_some().then_some(candidates);
        }
        Ok(outcome)
    }

    fn rebind(
        &self,
        view: &Synthesis<'_>,
        fabric: &Fabric<'_>,
        checks: &Checks<'_>,
        pins: &PinMap,
        mode: Rebind,
        direct: &mut Vec<(String, Circuit)>,
    ) -> Result<Option<(Delivery, Value)>, String> {
        let circuit = if let Some(id) = direct.iter().position(|(name, _)| *name == self.mapping) {
            if self.ranked.is_some() {
                direct[id].1.clone()
            } else {
                direct.swap_remove(id).1
            }
        } else if let Some(circuit) = self
            .mapping
            .strip_suffix("-replicated")
            .and_then(|base| direct.iter().find(|(name, _)| name == base))
            .and_then(|(_, source)| selection::replicate(source))
        {
            circuit
        } else {
            return Ok(None);
        };
        if circuit.cells.len() != self.cells.len() {
            return Ok(None);
        }
        let renames = if fabric.device.schema != 2 || self.ranked.is_some() {
            BTreeMap::new()
        } else if let Some(cache) = &self.timing {
            cache.lut_renames(&circuit).unwrap_or_default()
        } else if matches!(mode, Rebind::ParameterEdit) {
            self.cut_renames(&circuit).unwrap_or_default()
        } else {
            BTreeMap::new()
        };
        let mut drivers = drivers(&circuit);
        if !renames.is_empty() {
            for (name, _) in drivers.values_mut() {
                if let Some(prior) = renames.get(name.as_str()) {
                    *name = (*prior).to_owned();
                }
            }
        }
        let mut sites = Vec::new();
        let mut routes = BTreeMap::new();
        let mut changed = BTreeMap::new();
        let mut rewired = Vec::new();
        for cell in &circuit.cells {
            let name = renames
                .get(cell.name.as_str())
                .copied()
                .unwrap_or(&cell.name);
            let Some(old) = self.cells.get(name) else {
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
            let Rebind::Current(Some((Algorithm::Branch { threads }, seed))) = mode else {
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
            checks.bindings,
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
            ranked: None,
            router,
        };
        Ok(Some((delivery, reuse)))
    }
}

#[cfg(test)]
mod tests {
    use super::Proposal;
    use crate::fabric::{
        description,
        pir::{selection::PASSES, Fabric, Synthesis},
        profile::Profile,
    };

    #[test]
    fn ranking_misses_search_the_current_covers_without_regenerating_them() {
        let model = include_str!("../../../experiments/stage185/hardware/lanes/device.toml");
        let desc = description::compile(model).unwrap();
        let fabric = Fabric::from_description(&desc).for_session();
        let board: serde_json::Value = serde_json::from_str(include_str!(
            "../../../experiments/stage185/hardware/lanes/pins.json"
        ))
        .unwrap();
        let pins = serde_json::from_value(board["pins"].clone()).unwrap();
        let source = include_str!("../../../experiments/stage185/hardware/lanes/lanes.xum");
        let compile = |text: &str| {
            crate::compile_with_timing("lanes.xum", text, &Default::default(), &[]).unwrap()
        };
        let initial = compile(source);
        let mut delivery = Synthesis {
            design: &initial.design,
            timing: &initial.timing,
        }
        .run_indexed(
            &fabric,
            &desc.bindings,
            &pins,
            1,
            Some(Profile::Area3),
            None,
        )
        .unwrap();
        let prior = Proposal::capture(&fabric, &mut delivery).unwrap();
        for (text, expected, hit) in [
            (format!("\n{source}"), 0x6e, true),
            (source.replace("a ^ b", "a & b"), 0x1e, false),
        ] {
            let next = compile(&text);
            let view = Synthesis {
                design: &next.design,
                timing: &next.timing,
            };
            PASSES.set(0);
            let (delivery, reuse) = prior
                .rerank(
                    &view,
                    &fabric,
                    &desc.bindings,
                    &pins,
                    Profile::Area3,
                    (1, None),
                )
                .unwrap();
            assert_eq!(PASSES.get(), 1);
            assert_eq!(reuse.is_some(), hit);
            assert_eq!(delivery.image, [0, expected, 0, 0, 0, 0, 0, 0, 0]);
            if !hit {
                assert_eq!(
                    delivery.optimization["candidates"]
                        .as_array()
                        .unwrap()
                        .len(),
                    9
                );
            }
        }
    }

    #[test]
    fn changes_outside_the_winner_must_reopen_the_selection() {
        let part = include_str!("../../../experiments/stage195/pins/device.toml");
        let source = include_str!("../../../experiments/stage195/pins/mask.xum");
        let board: serde_json::Value =
            serde_json::from_str(include_str!("../../../experiments/stage195/pins/pins.json"))
                .unwrap();
        let pins = serde_json::from_value(board["pins"].clone()).unwrap();
        let desc = description::compile(part).unwrap();
        let fabric = Fabric::from_description(&desc).for_session();
        let top = crate::compile_with_timing("mask.xum", source, &Default::default(), &[]).unwrap();
        let view = Synthesis {
            design: &top.design,
            timing: &top.timing,
        };
        let mut delivery = view
            .run_indexed(
                &fabric,
                &desc.bindings,
                &pins,
                1,
                Some(Profile::Timing3),
                None,
            )
            .unwrap();
        assert_eq!(delivery.mapping, "compact-arrival");
        let mut prior = Proposal::capture(&fabric, &mut delivery).unwrap();
        let hit = |p: &Proposal| {
            p.reconsider(&view, &fabric, &desc.bindings, &pins, None)
                .unwrap()
                .is_some()
        };
        assert!(hit(&prior));
        {
            let covers = prior.ranked.as_mut().unwrap();
            let losing = covers
                .direct
                .iter_mut()
                .find(|(name, _)| name == "compact")
                .unwrap();
            let cell = losing
                .1
                .cells
                .iter_mut()
                .find(|cell| cell.kind == "lut")
                .unwrap();
            cell.params[0] ^= 1;
        }
        assert!(!hit(&prior));
        let direct = &mut prior.ranked.as_mut().unwrap().direct;
        let losing = direct
            .iter_mut()
            .find(|(name, _)| name == "compact")
            .unwrap();
        losing
            .1
            .cells
            .iter_mut()
            .find(|cell| cell.kind == "lut")
            .unwrap()
            .params[0] ^= 1;
        direct.reverse();
        assert!(!hit(&prior));
        prior.ranked.as_mut().unwrap().direct.reverse();
        prior
            .ranked
            .as_mut()
            .unwrap()
            .conflicts
            .push("obsolete route".into());
        assert!(!hit(&prior));
        prior.ranked.as_mut().unwrap().conflicts.clear();
        assert!(hit(&prior));
    }
}
