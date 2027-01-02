//! Propose a tree for an equality that ordinary bit cuts cannot afford.
//! Connectivity suggests a grouping only: synthesis checks the whole
//! equation and the ordinary physical solver must still place and route it.
use super::{synth, Circuit, Fabric, PinMap};
use crate::fabric::{
    description::adder::Shape,
    discrete_register,
    synth::equality::{Plan, Step},
    Site, Wire,
};
use crate::ir::{Bin, Design, Op, Role, Signal};
use std::collections::{HashMap, HashSet, VecDeque};

type Covers = Result<Vec<(String, Circuit)>, String>;

pub(super) fn extend(
    ordinary: Covers,
    design: &Design,
    fabric: &Fabric<'_>,
    pins: &PinMap,
) -> Covers {
    if fabric.device.schema != 2 {
        return ordinary;
    }
    // At most one extra lowering. Small compares, pure table fabrics and
    // fabrics with no related contacts continue through the original path.
    let candidate = design
        .nodes
        .iter()
        .enumerate()
        .filter_map(|(id, node)| {
            let Op::Binary(Bin::Eq, a, b) = node.op else {
                return None;
            };
            let name = match (&design.nodes[a].op, &design.nodes[b].op) {
                (Op::Ref(name), Op::Const(_)) | (Op::Const(_), Op::Ref(name)) => name,
                _ => return None,
            };
            Some((design.nodes[a].ty.width(), id, name))
        })
        .max();
    let Some((width, id, name)) = candidate else {
        return ordinary;
    };
    if width <= 2 {
        return ordinary;
    }
    let Some(word) = design.signals.iter().find(|s| &s.name == name) else {
        return ordinary;
    };
    let mut probe = Probe {
        fabric,
        remaining: 1 << 20,
    };
    let Some(plan) = probe.plan(design, pins, id, word, width) else {
        return ordinary;
    };
    let Ok(matches) = synth::mapped(design, fabric.device, Some(&plan)) else {
        return ordinary;
    };
    let mut extra = matches
        .into_iter()
        .filter(|(_, circuit)| {
            circuit
                .cells
                .iter()
                .any(|cell| cell.name.starts_with("$eq"))
        })
        .map(|(name, circuit)| (format!("word-match-{name}"), circuit))
        .peekable();
    if extra.peek().is_none() {
        return ordinary;
    }
    let mut covers = ordinary.unwrap_or_default();
    covers.extend(extra);
    Ok(covers)
}

struct Probe<'a> {
    fabric: &'a Fabric<'a>,
    remaining: usize,
}

fn contact(site: &Site) -> Option<usize> {
    let rows = if site.kind == "lut" {
        site.params.len()
    } else {
        let bits = site.kind.strip_prefix("truth:")?;
        if bits.bytes().filter(|&bit| bit == b'1').count() != 1 {
            return None;
        }
        bits.len()
    };
    (rows >= 4 && rows.is_power_of_two()).then(|| rows.ilog2() as usize)
}

fn pads(sites: &[Site], pins: &PinMap, word: &Signal, input: bool) -> Option<Vec<Wire>> {
    let (kind, pin) = if input {
        ("input", "O")
    } else {
        ("output", "I")
    };
    let ports: HashMap<_, _> = sites
        .iter()
        .filter(|s| s.kind == kind)
        .filter_map(|s| Some((s.pad.as_ref()?, *s.pins.get(pin)?)))
        .collect();
    (0..word.ty.width())
        .map(|i| {
            let label = format!("{}[{i}]", word.name);
            ports.get(pins.get(&label)?).copied()
        })
        .collect()
}

impl Probe<'_> {
    // Enumerate distinct same-phase drivers, recording each one's shortest
    // path. Trying both ends of this order also explores a distributed cone
    // when every pin has tempting one-hop shortcuts into another branch.
    fn drivers(&mut self, pin: Wire, sources: &HashSet<Wire>) -> Option<Vec<Wire>> {
        self.fabric.graph.edges.get(pin as usize)?;
        let mut seen = HashSet::from([(pin, false)]);
        let mut queue = VecDeque::from([(pin, false)]);
        let mut choices = Vec::new();
        while let Some((wire, phase)) = queue.pop_front() {
            let incoming = self.fabric.incoming.at(wire);
            self.remaining = self.remaining.checked_sub(1 + incoming.len())?;
            if !phase && sources.contains(&wire) {
                choices.push(wire);
                continue;
            }
            for &(from, ordinal) in incoming {
                let i = ordinal as usize;
                if self.fabric.incoming.disabled_switch(from, i).is_none() {
                    let state = (
                        from,
                        phase ^ self.fabric.graph.edges[from as usize][i].invert,
                    );
                    if seen.insert(state) {
                        queue.push_back(state);
                    }
                }
            }
        }
        Some(choices)
    }

    fn plan(
        &mut self,
        design: &Design,
        pins: &PinMap,
        id: usize,
        word: &Signal,
        width: usize,
    ) -> Option<Plan> {
        let sites = &self.fabric.device.sites;
        self.remaining = self
            .remaining
            .checked_sub(width)?
            .checked_sub(sites.len())?;
        let mut gates = Vec::new();
        for site in sites {
            self.remaining = self
                .remaining
                .checked_sub(site.kind.len() + site.params.len())?;
            if let Some(arity) = contact(site) {
                if arity >= width {
                    return None;
                }
                gates.push((site, arity));
            }
        }
        if !gates.iter().any(|(s, _)| s.kind != "lut") {
            return None;
        }
        let inputs = match word.role {
            Role::Input => pads(sites, pins, word, true)?
                .into_iter()
                .map(|wire| vec![wire])
                .collect(),
            Role::Reg { .. } => self.registers(design, pins, word)?,
            _ => return None,
        };
        let mut sources: HashSet<_> = inputs.iter().flatten().copied().collect();
        for &(gate, _) in &gates {
            sources.insert(*gate.pins.get("O")?);
        }
        let mut contacts = HashMap::new();
        for &(site, arity) in &gates {
            let mut drivers = Vec::with_capacity(arity);
            for i in 0..arity {
                drivers.push(self.drivers(*site.pins.get(&format!("I{i}"))?, &sources)?);
            }
            if drivers.iter().all(|row| !row.is_empty()) {
                contacts.insert(site.pins["O"], (site.kind.as_str(), drivers));
            }
        }
        for distributed in [false, true] {
            let Some(anchors) = assign(&inputs, distributed) else {
                continue;
            };
            for &(gate, _) in &gates {
                self.remaining = self.remaining.checked_sub(1)?;
                let root = gate.pins["O"];
                if let Some(tree) = self.tree(root, &anchors, &contacts, distributed) {
                    if let Some(plan) = Plan::check(design, id, tree) {
                        return Some(plan);
                    }
                }
                if self.remaining == 0 {
                    return None;
                }
            }
        }
        None
    }

    // A directly observed state has explicit bit order. Otherwise an
    // increment consuming that state supplies ordered operand contacts,
    // linked by each segment's carry rather than by declaration order.
    fn registers(
        &mut self,
        design: &Design,
        pins: &PinMap,
        word: &Signal,
    ) -> Option<Vec<Vec<Wire>>> {
        let sites = &self.fabric.device.sites;
        let sources: HashSet<_> = sites
            .iter()
            .filter(|s| discrete_register(&s.kind))
            .filter_map(|s| s.pins.get("Q").copied())
            .collect();
        let observed = design.signals.iter().find_map(|s| match s.role {
            Role::Output { drive } if matches!(&design.nodes[drive].op, Op::Ref(n) if n == &word.name) => Some(s),
            _ => None,
        });
        let terminals = if let Some(output) = observed {
            pads(sites, pins, output, false)?
        } else {
            let consumes_word = |a: usize, b: usize| {
                matches!(&design.nodes[a].op, Op::Ref(n) if n == &word.name)
                    && matches!(&design.nodes[b].op, Op::Const(k) if k.bits() == 1)
            };
            if !design.nodes.iter().any(|node| matches!(node.op,
                Op::Binary(Bin::AddWrap | Bin::AddWide, a, b) if consumes_word(a,b) || consumes_word(b,a)
            )) {
                return None;
            }
            chain(sites, word.ty.width())?
        };
        terminals
            .into_iter()
            .map(|pin| self.drivers(pin, &sources))
            .collect()
    }

    // Iterative postorder; disallow cycles, sharing and repeated leaves.
    // The result contains only operand offsets and earlier step numbers.
    fn tree<'d>(
        &mut self,
        root: Wire,
        anchors: &HashMap<Wire, usize>,
        contacts: &Contacts<'d>,
        distributed: bool,
    ) -> Option<Vec<Step<'d>>> {
        let mut tree = Vec::new();
        let mut seen = HashSet::new();
        let mut indices = HashMap::new();
        let mut leaves = 0;
        let mut stack = vec![(root, false)];
        while let Some((wire, finish)) = stack.pop() {
            if !finish {
                if !seen.insert(wire) {
                    return None;
                }
                if let Some(&bit) = anchors.get(&wire) {
                    leaves += 1;
                    indices.insert(wire, bit);
                    continue;
                }
            }
            let (kind, drivers) = contacts.get(&wire)?;
            let children = drivers.iter().map(|row| {
                if distributed {
                    row[row.len() - 1]
                } else {
                    row[0]
                }
            });
            if finish {
                let inputs = children.map(|child| indices[&child]).collect();
                indices.insert(wire, anchors.len() + tree.len());
                tree.push(Step { kind, inputs });
            } else {
                // A complete tree may materialize its local truth rows again
                // under a different root. Charge these before allocating.
                let rows = 1usize << drivers.len();
                self.remaining = self.remaining.saturating_sub(drivers.len() + rows);
                if self.remaining == 0 {
                    return None;
                }
                stack.push((wire, true));
                stack.extend(children.rev().map(|child| (child, false)));
            }
        }
        (leaves == anchors.len()).then_some(tree)
    }
}

type Contacts<'d> = HashMap<Wire, (&'d str, Vec<Vec<Wire>>)>;

fn assign(inputs: &[Vec<Wire>], distributed: bool) -> Option<HashMap<Wire, usize>> {
    // Reserve constrained terminals first, so a pin with two choices
    // cannot steal the only driver of a sibling with one choice.
    let mut order: Vec<_> = inputs.iter().enumerate().collect();
    order.sort_by_key(|(_, options)| options.len());
    let mut assigned = HashMap::new();
    for (bit, choices) in order {
        let available = |wire: &&Wire| !assigned.contains_key(*wire);
        let &wire = if distributed {
            choices.iter().rev().find(available)?
        } else {
            choices.iter().find(available)?
        };
        assigned.insert(wire, bit);
    }
    Some(assigned)
}

// Follow one unbranched, directly cascaded incrementer. A carry-entry
// low bit is also a possible operand, preceding all segment inputs.
fn chain(sites: &[Site], width: usize) -> Option<Vec<Wire>> {
    let mut start = None;
    let mut next = HashMap::new();
    let mut outputs = HashSet::new();
    for site in sites {
        let Some(shape) = Shape::parse(&site.kind) else {
            continue;
        };
        if shape.pair || shape.initial == Some(false) {
            continue;
        }
        if shape.initial.is_some() {
            if start.replace((site, shape)).is_some() {
                return None;
            }
        } else if next.insert(*site.pins.get("CI")?, (site, shape)).is_some() {
            return None;
        }
        if shape.output {
            outputs.insert(*site.pins.get("QCO")?);
        }
    }
    let mut pins = Vec::new();
    if start.is_none() {
        let mut heads = next.keys().filter(|wire| !outputs.contains(*wire));
        let &head = heads.next()?;
        if heads.next().is_some() {
            return None;
        }
        pins.push(head);
        start = next.remove(&head);
    }
    while let Some((site, shape)) = start {
        if shape.width > width - pins.len() {
            return None;
        }
        for i in 0..shape.width {
            pins.push(*site.pins.get(&format!("A{i}"))?);
        }
        if pins.len() == width {
            return Some(pins);
        }
        start = next.remove(site.pins.get("QCO")?);
    }
    None
}
