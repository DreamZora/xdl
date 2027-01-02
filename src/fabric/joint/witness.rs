//! Inspect declarations only after all proposals fail. The search may have
//! stopped before reaching these terminals, even on a very small graph.
use super::{pnr, Circuit, Decisions, PinMap};
use std::collections::{BTreeMap, BTreeSet};

const EXAMPLES: usize = 8;
const EDGES_PER_INPUT: usize = 4;

impl Decisions<'_> {
    pub(in crate::fabric) fn branch_witnesses(
        &self,
        index: &pnr::Incoming<'_>,
        covers: &[(String, Circuit)],
        pins: &PinMap,
    ) -> Vec<String> {
        if self.rules.switches.is_empty() || index.check_graph(self.graph).is_err() {
            return Vec::new();
        }
        // Restrict examples to compatible site kinds and actual input pins.
        // Membership does not imply that a site is required or selected.
        let mut inputs: BTreeMap<_, BTreeSet<&String>> = BTreeMap::new();
        for (_, circuit) in covers {
            for cell in &circuit.cells {
                let key = (&cell.kind, pins.get(&cell.name), cell.params.len());
                inputs.entry(key).or_default().extend(cell.inputs.keys());
            }
        }
        let mut sinks = BTreeMap::new();
        let mut fixed = BTreeMap::new();
        for site in &self.device.sites {
            let key = (&site.kind, site.pad.as_ref(), site.params.len());
            let Some(ports) = inputs.get(&key) else {
                continue;
            };
            for (pin, &wire) in &site.pins {
                if ports.contains(pin) {
                    sinks.entry(wire).or_insert((&site.name, pin));
                }
            }
            for &write in &site.writes {
                fixed.entry(write).or_insert(&site.name);
            }
        }

        let mut notes = Vec::new();
        for (wire, (site, pin)) in sinks {
            if notes.len() == EXAMPLES {
                break;
            }
            if wire >= self.device.wires {
                continue;
            }
            let incoming = index.at(wire);
            if incoming.is_empty()
                || incoming
                    .iter()
                    .any(|&(w, i)| index.disabled_switch(w, i as usize).is_none())
            {
                continue;
            }
            let mut edges = incoming
                .iter()
                .take(EDGES_PER_INPUT)
                .map(|&(from, ordinal)| {
                    let name = self.switch_name((from, ordinal as usize));
                    format!("{name:?} from wire {from}")
                })
                .collect::<Vec<_>>();
            if incoming.len() > edges.len() {
                edges.push(format!("truncated: {} more", incoming.len() - edges.len()));
            }
            notes.push(format!(
                "{site}.{pin} on wire {wire}: all {} incoming switches disabled (including {})",
                incoming.len(),
                edges.join(", ")
            ));
        }

        // A switch may be several hops upstream of a pin. Check its actual
        // writes, not merely the final edge, and ignore disabled choices.
        let limit = notes.len() + EXAMPLES;
        for (&(from, ordinal), item) in &self.rules.switches {
            if notes.len() == limit || fixed.is_empty() {
                break;
            }
            if index.disabled_switch(from, ordinal).is_some() {
                continue;
            }
            let edge = self.graph.edges[from as usize][ordinal];
            for &write in self.graph.settings(edge) {
                if let Some(site) = fixed.get(&(write ^ 1)) {
                    notes.push(format!(
                        "configuration bit {}: site {site} requires {}, switch {:?} (wire {from} -> {}) requires {}",
                        write >> 1, (write ^ 1) & 1, item.name, edge.to, write & 1
                    ));
                    break;
                }
            }
        }
        if !notes.is_empty() {
            notes.insert(
                0,
                "candidate restrictions from declarations (not proof that all placements fail)"
                    .into(),
            );
        }
        notes
    }
}
