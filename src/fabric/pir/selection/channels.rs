//! Reconstruct energized conductors from the final bit values after the
//! independent legality checks. A dangling default branch need not occur in
//! the route proposal, but still occupies every channel it traverses.
use crate::fabric::{
    configure::Values, description::channels::Channel, pir::Configuration, Device, Wire,
};
use num_rational::BigRational;
use num_traits::Zero;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, HashSet};

pub(super) struct Channels {
    sections: Vec<(String, u32)>,
    membership: HashMap<Wire, Vec<usize>>,
}

impl Channels {
    pub(super) fn read(device: &Device, bindings: &Value) -> Result<Option<Self>, String> {
        let Some(data) = bindings.get("channels") else {
            return Ok(None);
        };
        let records = BTreeMap::<String, Channel<Wire>>::deserialize(data)
            .map_err(|e| format!("channel bindings: {e}"))?;
        let mut sections = Vec::new();
        let mut membership = HashMap::<Wire, Vec<usize>>::new();
        for (name, channel) in records {
            let index = sections.len();
            if channel.capacity == 0 || channel.wires.len() != channel.capacity as usize {
                return Err(format!("channel {name:?}: inconsistent capacity"));
            }
            for wire in channel.wires {
                let entries = membership.entry(wire).or_default();
                if wire >= device.wires || entries.last() == Some(&index) {
                    return Err(format!(
                        "channel {name:?}: invalid or duplicate wire {wire}"
                    ));
                }
                entries.push(index);
            }
            sections.push((name, channel.capacity));
        }
        Ok(Some(Self {
            sections,
            membership,
        }))
    }

    pub(super) fn measure(
        &self,
        checked: &Configuration<'_>,
        external_sources: &[Wire],
    ) -> (BigRational, Value) {
        let problem = &checked.physical.problem;
        let device = problem.fabric.device;
        let graph = problem.fabric.graph;
        let mut todo = external_sources.to_vec();
        for (cell, &site) in problem.circuit.cells.iter().zip(&checked.layout().sites) {
            todo.extend(cell.outputs.keys().map(|pin| device.sites[site].pins[pin]));
        }
        let mut active = HashSet::new();
        let mut covered = 0usize;
        let mut counts = vec![0u32; self.sections.len()];
        while let Some(wire) = todo.pop() {
            if !active.insert(wire) {
                continue;
            }
            if let Some(sections) = self.membership.get(&wire) {
                covered += 1;
                for &index in sections {
                    counts[index] += 1;
                }
            }
            for &edge in &graph.edges[wire as usize] {
                if graph
                    .settings(edge)
                    .iter()
                    .all(|&w| checked.bits.bit((w >> 1) as usize) == (w & 1) as u8)
                {
                    todo.push(edge.to);
                }
            }
        }
        let mut used = BTreeMap::new();
        let mut peak = BigRational::zero();
        let mut limiting = Vec::new();
        for ((name, capacity), n) in self.sections.iter().zip(counts) {
            used.insert(name, n);
            if n == 0 {
                continue;
            }
            let pressure = BigRational::new(n.into(), (*capacity).into());
            if pressure > peak {
                limiting.clear();
                peak = pressure;
                limiting.push(name);
            } else if pressure == peak {
                limiting.push(name);
            }
        }
        (
            peak,
            json!({
                "used":used, "limiting":limiting,
                "coverage":{
                    "device_wires":device.wires, "declared_wires":self.membership.len(),
                    "energized_wires":active.len(), "covered_energized_wires":covered,
                }
            }),
        )
    }
}
