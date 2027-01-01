//! Match checked word operations before bit-level decomposition. A cover
//! replaces a cone, not its users: a tapped product or pre-sum stays live.
use super::{bus, Cell, Circuit, Network, Word};
use crate::fabric::description::products::Shape;
use crate::ir::{Bin, Design, Id, Op, Role};
use std::collections::{BTreeMap, HashMap};

#[derive(PartialEq)]
pub(super) struct Binding {
    kind: String,
    a: Id,
    b: Id,
    pre_add: Option<Id>,
    addend: Option<Id>,
}

impl Binding {
    pub fn emit(&self, id: Id, values: &[Word], logic: &mut Network) -> Word {
        let result = logic.word(values[self.a].len() + values[self.b].len());
        let mut inputs: BTreeMap<_, _> = bus("A", &values[self.a])
            .chain(bus("B", &values[self.b]))
            .collect();
        if let Some(d) = self.pre_add {
            inputs.extend(bus("D", &values[d]));
        }
        if let Some(c) = self.addend {
            inputs.extend(bus("C", &values[c]));
        }
        logic.cells.push(Cell {
            name: format!("$product{id}"),
            kind: self.kind.clone(),
            inputs,
            outputs: bus("Q", &result).collect(),
            params: vec![],
        });
        result
    }
}

#[derive(Default)]
pub(super) struct Plan {
    pub bindings: BTreeMap<Id, Binding>,
    pub needed: Vec<bool>,
}

struct Matcher<'a> {
    design: &'a Design,
    lets: &'a HashMap<&'a str, Id>,
    origin: Vec<Id>,
    zero_msb: Vec<bool>,
    roots: Vec<bool>,
}

impl<'a> Matcher<'a> {
    fn new(design: &'a Design, lets: &'a HashMap<&'a str, Id>) -> Self {
        let mut roots = vec![false; design.nodes.len()];
        for s in &design.signals {
            match &s.role {
                Role::Output { drive } => roots[*drive] = true,
                Role::Reg { next, reset } => {
                    roots[*next] = true;
                    if let Some(id) = reset {
                        roots[*id] = true;
                    }
                }
                Role::SyncLevel { source, .. } => {
                    if let Some(&bind) = lets.get(source.as_str()) {
                        roots[bind] = true;
                    }
                }
                _ => (),
            }
        }
        for m in &design.memories {
            roots[m.read.address] = true;
            if let Some(id) = m.read.enable {
                roots[id] = true;
            }
            if let Some(w) = &m.write {
                roots[w.address] = true;
                roots[w.data] = true;
                roots[w.enable] = true;
                if let Some(id) = w.mask {
                    roots[id] = true;
                }
            }
        }
        let mut origin = Vec::<Id>::with_capacity(roots.len());
        let mut zero_msb = Vec::<bool>::with_capacity(roots.len());
        for (id, node) in design.nodes.iter().enumerate() {
            let (source, zero) = match &node.op {
                Op::Ref(name) => lets
                    .get(name.as_str())
                    .map_or((id, false), |&bind| (origin[bind], zero_msb[bind])),
                Op::Const(word) => (id, !word.bit((node.ty.width() - 1) as u64)),
                Op::Binary(Bin::Cat, high, _) => (id, zero_msb[*high]),
                _ => (id, false),
            };
            origin.push(source);
            zero_msb.push(zero);
        }
        Self {
            design,
            lets,
            origin,
            zero_msb,
            roots,
        }
    }

    // Both adders wrap at the declared operand width. A carry-preserving
    // addition may still feed a separate multiplier, but is never absorbed.
    fn sum(&self, id: Id) -> Option<(Id, Id)> {
        match self.design.nodes[self.origin[id]].op {
            Op::Binary(Bin::AddWrap, x, y) => Some((x, y)),
            _ => None,
        }
    }

    fn product(
        &self,
        id: Id,
        addend: Option<Id>,
        pre: bool,
        only: Option<Bin>,
        available: &HashMap<&str, usize>,
    ) -> Option<Binding> {
        let nodes = &self.design.nodes;
        let Op::Binary(op @ (Bin::UMul | Bin::SMul), x, y) = nodes[self.origin[id]].op else {
            return None;
        };
        if only.is_some_and(|wanted| wanted != op) {
            return None;
        }
        let signed = op == Bin::SMul;
        for fold in [true, false] {
            for (left, b) in [(x, y), (y, x)] {
                let (a, pre_add) = if fold {
                    let Some((a, d)) = self.sum(left).filter(|_| pre) else {
                        continue;
                    };
                    (a, Some(d))
                } else {
                    (left, None)
                };
                // A known zero sign bit is the sole case where changing an
                // operand's interpretation leaves its integer value intact.
                for (signed_a, signed_b) in [
                    (signed, signed),
                    (!signed, signed),
                    (signed, !signed),
                    (!signed, !signed),
                ] {
                    if signed_a != signed && !self.zero_msb[left]
                        || signed_b != signed && !self.zero_msb[b]
                    {
                        continue;
                    }
                    let kind = Shape {
                        a: nodes[a].ty.width(),
                        b: nodes[b].ty.width(),
                        signed_a,
                        signed_b,
                        pre_add: pre_add.is_some(),
                        addend: addend.is_some(),
                    }
                    .kind();
                    if available.get(kind.as_str()).is_some_and(|&n| n > 0) {
                        return Some(Binding {
                            kind,
                            a,
                            b,
                            pre_add,
                            addend,
                        });
                    }
                }
            }
        }
        None
    }

    fn plan(&self, modes: &HashMap<&str, usize>, pre: bool, post: bool, only: Option<Bin>) -> Plan {
        let mut available = modes.clone();
        let mut needed = self.roots.clone();
        let mut bindings = BTreeMap::new();
        for (id, node) in self.design.nodes.iter().enumerate().rev() {
            if !needed[id] {
                continue;
            }
            let selected = match &node.op {
                Op::Binary(Bin::AddWrap, x, y) if post => self
                    .product(*x, Some(*y), pre, only, &available)
                    .or_else(|| self.product(*y, Some(*x), pre, only, &available)),
                Op::Binary(Bin::UMul | Bin::SMul, _, _) => {
                    self.product(id, None, pre, only, &available)
                }
                _ => None,
            };
            if let Some(binding) = selected {
                *available.get_mut(binding.kind.as_str()).unwrap() -= 1;
                needed[binding.a] = true;
                needed[binding.b] = true;
                if let Some(d) = binding.pre_add {
                    needed[d] = true;
                }
                if let Some(c) = binding.addend {
                    needed[c] = true;
                }
                bindings.insert(id, binding);
            } else {
                for input in node.op.operands() {
                    needed[input] = true;
                }
                if let Op::Ref(name) = &node.op {
                    if let Some(&bind) = self.lets.get(name.as_str()) {
                        needed[bind] = true;
                    }
                }
            }
        }
        Plan { bindings, needed }
    }
}

pub(super) fn covers(
    design: &Design,
    lets: &HashMap<&str, Id>,
    modes: &HashMap<&str, usize>,
    mut lower: impl FnMut(&Plan) -> Result<Vec<(String, Circuit)>, String>,
) -> Result<Vec<(String, Circuit)>, String> {
    let matcher = Matcher::new(design, lets);
    let hard = matcher.plan(modes, true, true, None);
    if hard.bindings.is_empty() {
        return lower(&Plan::default());
    }
    let mut plans = vec![("product", hard)];
    let logic = modes.keys().any(|k| *k == "lut" || k.starts_with("truth:"));
    if logic {
        // Each policy changes which cones are replaced, not the semantics
        // or routing constraints. Keep alternatives for contested modes.
        let fused = plans[0]
            .1
            .bindings
            .values()
            .any(|b| b.pre_add.is_some() || b.addend.is_some());
        let mixed = [Bin::SMul, Bin::UMul].into_iter().all(|op| {
            design
                .nodes
                .iter()
                .any(|n| matches!(n.op, Op::Binary(bin, _, _) if bin == op))
        });
        for (label, pre, post, only) in [
            ("pre", true, false, None),
            ("post", false, true, None),
            ("multiply", false, false, None),
            // Shared sign controls may leave room for just one of the
            // two interpretations. Move the other to general logic.
            ("signed", true, true, Some(Bin::SMul)),
            ("unsigned", true, true, Some(Bin::UMul)),
        ] {
            if only.is_some() && !mixed || only.is_none() && !fused {
                continue;
            }
            let plan = matcher.plan(modes, pre, post, only);
            if !plan.bindings.is_empty() && !plans.iter().any(|(_, p)| p.bindings == plan.bindings)
            {
                plans.push((label, plan));
            }
        }
        plans.push(("logic", Plan::default()));
    }

    let mut covers = Vec::new();
    let mut failure = None;
    for (label, plan) in plans {
        match lower(&plan) {
            Ok(candidates) => covers.extend(
                candidates
                    .into_iter()
                    .map(|(kind, c)| (format!("{label}-{kind}"), c)),
            ),
            Err(error) => {
                failure.get_or_insert(error);
            }
        }
    }
    if covers.is_empty() {
        Err(failure.expect("at least one product plan"))
    } else {
        Ok(covers)
    }
}
