//! A conditional constant can leave some lanes connected directly to the
//! opposite arm. This is a two-state *physical cover*, not an IR rewrite.
use super::{binary, Circuit, Logic};
use crate::ir::{Bin, Design, Id, Op, Role};
use num_bigint::BigUint;
use std::collections::HashMap;

pub(super) type Plan = HashMap<Id, Bypass>;

pub(super) struct Bypass {
    pub data: Id,
    pub lanes: Vec<bool>,
}

// No input or register is assumed to have a particular value at startup.
// Some(bit) means that all binary assignments under this guard agree.
type Bit = Option<bool>;

struct Partial;
impl Logic for Partial {
    type Bit = Option<bool>;

    fn zero(&mut self) -> Bit {
        Some(false)
    }
    fn one(&mut self) -> Bit {
        Some(true)
    }
    fn invert(&mut self, bit: Bit) -> Bit {
        bit.map(|v| !v)
    }
    fn gate(&mut self, op: &'static str, a: Bit, b: Bit) -> Bit {
        match op {
            "$_XOR_" => Some(a? ^ b?),
            "$_AND_" if a == Some(false) || b == Some(false) => Some(false),
            "$_OR_" if a == Some(true) || b == Some(true) => Some(true),
            "$_AND_" => Some(a? & b?),
            "$_OR_" => Some(a? | b?),
            _ => unreachable!("bit lowering emitted an unknown gate"),
        }
    }
    fn choose(&mut self, sel: Bit, yes: Bit, no: Bit) -> Bit {
        match sel {
            Some(true) => yes,
            Some(false) => no,
            None if yes == no => yes,
            None => None,
        }
    }
}

struct Graph<'a> {
    design: &'a Design,
    bindings: &'a HashMap<&'a str, Id>,
    inputs: HashMap<&'a str, usize>,
    remaining: usize,
}

impl<'a> Graph<'a> {
    fn charge(&mut self, count: usize) -> Option<()> {
        self.remaining = self.remaining.saturating_sub(count);
        (self.remaining > 0).then_some(())
    }

    fn origin(&mut self, mut id: Id) -> Option<Id> {
        let design = self.design;
        let nodes = &design.nodes;
        while let Op::Ref(name) = &nodes[id].op {
            self.charge(1)?;
            let Some(&next) = self.bindings.get(name.as_str()) else {
                break;
            };
            id = next;
        }
        Some(id)
    }

    fn constant(&mut self, id: Id) -> Option<&'a BigUint> {
        let id = self.origin(id)?;
        let node = &self.design.nodes[id];
        if let Op::Const(word) = &node.op {
            Some(word)
        } else {
            None
        }
    }

    // Traverse only necessary facts: a true AND or a false OR fixes both
    // children. A true OR, a false AND or a non-equality does not.
    fn assume(&mut self, condition: Id, selected: bool) -> Option<HashMap<&'a str, Vec<Bit>>> {
        let design = self.design;
        let mut facts: HashMap<&str, Vec<Bit>> = HashMap::new();
        let mut pending = vec![(condition, selected)];
        while let Some((id, value)) = pending.pop() {
            self.charge(1)?;
            let id = self.origin(id)?;
            let mut leaf = id;
            let literal = match design.nodes[id].op {
                Op::Not(input) => {
                    pending.push((input, !value));
                    continue;
                }
                Op::Binary(op @ (Bin::And | Bin::Or), x, y) if (op == Bin::And) == value => {
                    pending.extend([(x, value), (y, value)]);
                    continue;
                }
                Op::Binary(op @ (Bin::Eq | Bin::Ne), x, y) if (op == Bin::Eq) == value => {
                    if let Some(k) = self.constant(y) {
                        leaf = x;
                        Some(k)
                    } else {
                        leaf = y;
                        Some(self.constant(x)?)
                    }
                }
                Op::Ref(_) | Op::Slice { .. } => None,
                _ => return None,
            };
            let width = design.nodes[leaf].ty.width();
            self.charge(width)?;
            leaf = self.origin(leaf)?;
            let mut start = 0;
            while let Op::Slice { value, low } = design.nodes[leaf].op {
                self.charge(1)?;
                start += low;
                leaf = self.origin(value)?;
            }
            let Op::Ref(name) = &design.nodes[leaf].op else {
                return None;
            };
            let name = name.as_str();
            let bits = match facts.entry(name) {
                std::collections::hash_map::Entry::Occupied(entry) => entry.into_mut(),
                std::collections::hash_map::Entry::Vacant(entry) => {
                    let size = *self.inputs.get(name)?;
                    self.charge(size)?;
                    entry.insert(vec![None; size])
                }
            };
            for (i, slot) in bits[start..start + width].iter_mut().enumerate() {
                let bit = literal.map_or(value, |k| k.bit(i as u64));
                if slot.replace(bit).is_some_and(|previous| previous != bit) {
                    return None;
                }
            }
        }
        Some(facts)
    }

    // Use the existing word-to-bit decomposition on an explicit postorder
    // of the data arm. Do not walk through a state or inspect its next value.
    fn evaluate(&mut self, data: Id, facts: &HashMap<&str, Vec<Bit>>) -> Option<Vec<Bit>> {
        let design = self.design;
        let mut values: HashMap<Id, Vec<Bit>> = HashMap::new();
        let data = self.origin(data)?;
        let mut pending = vec![(data, false)];
        while let Some((id, visit)) = pending.pop() {
            if values.contains_key(&id) {
                continue;
            }
            let node = &design.nodes[id];
            if !visit {
                self.charge(node.ty.width())?;
                pending.push((id, true));
                for operand in node.op.operands() {
                    pending.push((self.origin(operand)?, false));
                }
                continue;
            }
            let word = match &node.op {
                Op::Ref(name) => facts.get(name.as_str())?.clone(),
                Op::Const(k) => (0..node.ty.width())
                    .map(|bit| Some(k.bit(bit as u64)))
                    .collect(),
                Op::Slice { value, low } => {
                    let value = self.origin(*value)?;
                    values[&value][*low..*low + node.ty.width()].to_vec()
                }
                Op::Not(input) => values[&self.origin(*input)?]
                    .iter()
                    .map(|v| v.map(|b| !b))
                    .collect(),
                Op::Binary(
                    op @ (Bin::AddWrap
                    | Bin::SubWrap
                    | Bin::AddWide
                    | Bin::And
                    | Bin::Or
                    | Bin::Xor
                    | Bin::Cat),
                    a,
                    b,
                ) => {
                    let a = self.origin(*a)?;
                    let b = self.origin(*b)?;
                    binary(&mut Partial, *op, &values[&a], &values[&b])
                }
                _ => return None,
            };
            values.insert(id, word);
        }
        values.remove(&data)
    }

    fn bypass(&mut self, condition: Id, yes: Id, no: Id) -> Option<Bypass> {
        let (selected, literal, data) = if let Some(word) = self.constant(yes) {
            (true, word, no)
        } else {
            (false, self.constant(no)?, yes)
        };
        if self.constant(data).is_some() {
            return None;
        }
        let facts = self.assume(condition, selected)?;
        let word = self.evaluate(data, &facts)?;
        let lanes: Vec<_> = word
            .iter()
            .enumerate()
            .map(|(i, value)| *value == Some(literal.bit(i as u64)))
            .collect();
        lanes
            .iter()
            .any(|&same| same)
            .then_some(Bypass { data, lanes })
    }
}

pub(super) fn analyze(design: &Design, bindings: &HashMap<&str, Id>) -> Plan {
    let mut plan = Plan::new();
    if design.domains.len() > 1
        || !design
            .nodes
            .iter()
            .any(|node| matches!(node.op, Op::Mux(..)))
    {
        return plan;
    }
    let inputs = design
        .signals
        .iter()
        .filter_map(|s| {
            (s.domain.as_deref() != Some("async")
                && matches!(s.role, Role::Input | Role::Reg { reset: Some(_), .. }))
            .then_some((s.name.as_str(), s.ty.width()))
        })
        .collect();
    let mut graph = Graph {
        design,
        bindings,
        inputs,
        remaining: 1 << 20,
    };
    for (id, node) in design.nodes.iter().enumerate() {
        if let Op::Mux(condition, yes, no) = node.op {
            if let Some(entry) = graph.bypass(condition, yes, no) {
                plan.insert(id, entry);
            }
            if graph.remaining == 0 {
                break;
            }
        }
    }
    plan
}

pub(super) fn covers(
    plan: &Plan,
    mut lower: impl FnMut(&Plan) -> Result<Vec<(String, Circuit)>, String>,
) -> Result<Vec<(String, Circuit)>, String> {
    let ordinary = lower(&Plan::new());
    if plan.is_empty() {
        return ordinary;
    }
    let Ok(additional) = lower(plan) else {
        return ordinary;
    };
    let mut results = ordinary.unwrap_or_default();
    for (label, circuit) in additional {
        if !results.iter().any(|(_, prior)| *prior == circuit) {
            results.push((format!("guarded-{label}"), circuit));
        }
    }
    Ok(results)
}
