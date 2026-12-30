//! Combine straight-line array updates *after* the ordinary type, domain,
//! priority and budget checks. Keep pieces in the existing hardware IR so all
//! backends consume the same graph. A later probe can restore intermediate
//! source values without evaluating them in the ordinary replay plan.
use super::*;
use crate::ir::Node;
use std::collections::HashMap;

#[derive(Clone, Copy)]
pub(crate) struct Update {
    pub input: Id,
    pub item: Id,
    pub low: usize,
    // The expansion owns exactly these trailing slices and concatenations.
    pub first: Id,
    pub result: Id,
}

#[derive(Debug, Default)]
pub(crate) struct Views {
    pub nodes: Vec<Node>,
    pub signals: Vec<Signal>,
    pub layouts: Payloads,
}

// A previous result is eligible only when the next update is its one
// reader. Observing that value in another expression (including an update's
// RHS), exporting it, or using a dynamic index splits the chain.
fn chains(d: &Design, updates: &[Update]) -> Vec<Vec<Update>> {
    let mut uses = HashMap::new();
    for node in &d.nodes {
        if let Op::Ref(name) = &node.op {
            *uses.entry(name.as_str()).or_insert(0usize) += 1;
        }
    }
    let bindings: HashMap<_, _> = d
        .signals
        .iter()
        .filter_map(|s| {
            if let Role::Let { bind } = s.role {
                if uses.get(s.name.as_str()) == Some(&1) {
                    return Some((s.name.as_str(), bind));
                }
            }
            None
        })
        .collect();
    let mut tails: HashMap<Id, usize> = HashMap::new();
    let mut groups: Vec<(BTreeSet<usize>, Vec<Update>)> = Vec::new();
    for &step in updates {
        let chain = match &d.nodes[step.input].op {
            Op::Ref(name) => bindings.get(name.as_str()).and_then(|id| tails.remove(id)),
            _ => None,
        };
        // A pack/reinterpret boundary may change the lane width without
        // changing the whole word. Only distinct *equal-sized* lanes are
        // disjoint by construction. Never cross a second write to one lane.
        let key = if let Some(i) = chain.filter(|&i| {
            let (offsets, steps) = &groups[i];
            d.nodes[steps[0].item].ty.width() == d.nodes[step.item].ty.width()
                && !offsets.contains(&step.low)
        }) {
            i
        } else {
            groups.push(Default::default());
            groups.len() - 1
        };
        groups[key].0.insert(step.low);
        groups[key].1.push(step);
        tails.insert(step.result, key);
    }
    groups
        .into_iter()
        .filter_map(|(_, v)| (v.len() > 1).then_some(v))
        .collect()
}

impl Builder {
    pub(in crate::elab) fn combine_updates(&mut self) -> Views {
        let updates = std::mem::take(&mut self.updates);
        if updates.len() < 2 {
            return Views::default();
        }
        let groups = chains(&self.design, &updates);
        if groups.is_empty() {
            return Views::default();
        }
        let old = std::mem::take(&mut self.design.nodes);
        #[derive(Clone, Copy)]
        enum Use {
            Hardware,
            Probe,
            Replaced,
        }
        let mut uses = vec![Use::Hardware; old.len()];
        let mut hidden = BTreeSet::new();
        let mut replacements = BTreeMap::new();
        for chain in groups {
            let end = chain.last().unwrap().result;
            for (i, update) in chain.iter().enumerate() {
                let usage = if update.result == end {
                    Use::Replaced
                } else {
                    Use::Probe
                };
                uses[update.first..=update.result].fill(usage);
                if i != 0 {
                    uses[update.input] = usage;
                }
                if update.result != end {
                    hidden.insert(update.result);
                }
            }
            replacements.insert(end, chain);
        }

        let mut views = Views::default();
        let mut target = vec![0; old.len()];
        let mut boundaries = vec![0; old.len() + 1];
        let mut debug_ids = Vec::new();
        for (id, mut node) in old.into_iter().enumerate() {
            boundaries[id] = self.design.nodes.len();
            if let Some(chain) = replacements.remove(&id) {
                // Operands have already been remapped. The last assignment
                // keeps its own name and location, even on a complete write.
                target[id] = self.assemble(&target, chain, node.at);
            } else if matches!(uses[id], Use::Probe) {
                debug_ids.push(id);
                views.nodes.push(node);
            } else if matches!(uses[id], Use::Hardware) {
                node.op.remap(&target);
                target[id] = self.design.nodes.len();
                self.design.nodes.push(node);
            }
        }
        let d = &mut self.design;
        *boundaries.last_mut().unwrap() = d.nodes.len();
        for (id, slot) in debug_ids.into_iter().zip(d.nodes.len()..) {
            target[id] = slot;
        }
        for node in &mut views.nodes {
            node.op.remap(&target);
        }
        for signal in std::mem::take(&mut d.signals) {
            let mut signal = signal;
            let remove = matches!(signal.role, Role::Let{bind} if hidden.contains(&bind));
            signal.role.remap(&target);
            if remove {
                if let Some(layout) = d.layouts.remove(&signal.name) {
                    views.layouts.insert(signal.name.clone(), layout);
                }
                views.signals.push(signal);
            } else {
                d.signals.push(signal);
            }
        }
        for m in &mut d.memories {
            m.remap_ports(&target);
        }
        for call in &mut d.instances {
            call.node_start = boundaries[call.node_start];
            for input in call.inputs.values_mut() {
                *input = target[*input];
            }
        }
        views
    }

    fn assemble(&mut self, target: &[Id], mut chain: Vec<Update>, at: Span) -> Id {
        let input = target[chain[0].input];
        let width = self.design.nodes[input].ty.width();
        chain.sort_unstable_by_key(|u| u.low);
        let mut end = 0;
        let mut pieces = Vec::new();
        for update in chain {
            if end < update.low {
                pieces.push(self.node(
                    at,
                    Type::Uint(update.low - end),
                    Op::Slice {
                        value: input,
                        low: end,
                    },
                ));
            }
            let item = target[update.item];
            pieces.push(item);
            end = update.low + self.design.nodes[item].ty.width();
        }
        if end < width {
            pieces.push(self.node(
                at,
                Type::Uint(width - end),
                Op::Slice {
                    value: input,
                    low: end,
                },
            ));
        }
        pieces.reverse();
        self.concatenate(pieces, at)
    }
}
