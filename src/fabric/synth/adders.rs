//! Word-level adder covers. Segment selection is independent of placement:
//! both internal carries and an exported final carry are real routed nets.
use super::{bus, Cell, Circuit, Logic, Network, Word};
use crate::fabric::description::adder::Shape;
use crate::ir::{Bin, Design, Id, Op};
use std::collections::{BTreeMap, HashMap};

const MAX_PLANS: usize = 16;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Entry {
    Pair,
    One,
    LowBit,
}

pub(super) struct Chain {
    operand: Id,
    other: Id,
    segments: Vec<Shape>,
}

impl Chain {
    fn split(&self) -> bool {
        self.segments[0].initial.is_none()
    }

    pub fn emit(&self, id: Id, wide: bool, values: &[Word], logic: &mut Network) -> Word {
        let mut word = Vec::with_capacity(values[self.operand].len() + usize::from(wide));
        // For x = 2*h + b, x+1 = 2*(h+b) + !b. Use normal logic
        // for the low sum; the *unmodified* bit drives the high chain.
        let mut carry = if self.split() {
            let bit = values[self.operand][0];
            word.push(logic.invert(bit));
            Some(bit)
        } else {
            None
        };
        for shape in &self.segments {
            let low = word.len();
            let bits = low..low + shape.width;
            let mut inputs: BTreeMap<_, _> =
                bus("A", &values[self.operand][bits.clone()]).collect();
            if shape.pair {
                inputs.extend(bus("B", &values[self.other][bits]));
            }
            if let Some(net) = carry {
                inputs.insert("CI".into(), net);
            }
            let sum = logic.word(shape.width);
            let mut outputs: BTreeMap<_, _> = bus("Q", &sum).collect();
            carry = shape.output.then(|| logic.net());
            if let Some(net) = carry {
                outputs.insert("QCO".into(), net);
            }
            word.extend(sum);
            logic.cells.push(Cell {
                name: format!("$add{id}_{low}"),
                kind: shape.kind(),
                inputs,
                outputs,
                params: Vec::new(),
            });
        }
        if wide {
            word.push(carry.expect("wide cover has a carry exit"));
        }
        word
    }
}

pub(super) type Plan<'a> = BTreeMap<Id, &'a Chain>;

// An explicit stack avoids recursion for fine-grained fabrics. Charge each
// attempted transition, not just completed covers or successful routes.
struct Inventory {
    shapes: Vec<Shape>,
    supply: Vec<usize>,
    remaining: usize,
}

impl Inventory {
    fn chains(&mut self, width: usize, wide: bool, a: Id, b: Id, entry: Entry) -> Vec<Chain> {
        let mut paths = Vec::new();
        let mut stack: Vec<(usize, usize)> = Vec::new();
        let mut offset = usize::from(entry == Entry::LowBit);
        if width <= offset {
            return paths;
        }
        let mut cursor = 0;
        loop {
            if offset == width {
                // Completed paths can share a long prefix. Account for each
                // stored copy, even when it took just one more transition.
                if self.remaining < stack.len() {
                    self.remaining = 0;
                    for (_, i) in stack {
                        self.supply[i] += 1;
                    }
                    break;
                }
                self.remaining -= stack.len();
                let segments = stack.iter().map(|&(_, i)| self.shapes[i]).collect();
                paths.push(Chain {
                    operand: a,
                    other: b,
                    segments,
                });
            }
            if offset == width || cursor == self.shapes.len() {
                let Some((previous, i)) = stack.pop() else {
                    break;
                };
                self.supply[i] += 1;
                offset = previous;
                cursor = i + 1;
                continue;
            }
            if self.remaining == 0 || paths.len() >= MAX_PLANS {
                for (_, i) in stack {
                    self.supply[i] += 1;
                }
                break;
            }
            self.remaining -= 1;
            let i = cursor;
            cursor += 1;
            let shape = self.shapes[i];
            if self.supply[i] == 0
                || shape.width > width - offset
                || shape.initial != (offset == 0).then_some(entry == Entry::One)
                || shape.pair != (entry == Entry::Pair)
                || (!shape.output && (wide || shape.width != width - offset))
            {
                continue;
            }
            self.supply[i] -= 1;
            stack.push((offset, i));
            offset += shape.width;
            cursor = 0;
        }
        paths
    }
}

pub(super) fn covers(
    design: &Design,
    lets: &HashMap<&str, Id>,
    modes: &HashMap<&str, usize>,
    mut lower: impl FnMut(&Plan<'_>) -> Result<Vec<(String, Circuit)>, String>,
) -> Result<Vec<(String, Circuit)>, String> {
    let mut available: Vec<_> = modes
        .iter()
        .filter_map(|(kind, &n)| Shape::parse(kind).map(|shape| (shape, n)))
        .collect();
    // Prefer larger segments; a wrapping addition need not drive an extra
    // output if there is an equally wide mode without that exit.
    available.sort_unstable_by_key(|(s, _)| (std::cmp::Reverse(s.width), *s));
    let (shapes, supply) = available.into_iter().unzip();
    let mut inventory = Inventory {
        shapes,
        supply,
        remaining: 1 << 20,
    };
    let mut one = vec![false; design.nodes.len()];
    let mut choices = Vec::new();
    for (id, node) in design.nodes.iter().enumerate() {
        let (wide, a, b) = match &node.op {
            Op::Ref(name) => {
                one[id] = lets.get(name.as_str()).is_some_and(|&i| one[i]);
                continue;
            }
            Op::Const(word) => {
                one[id] = word.bits() == 1;
                continue;
            }
            Op::Binary(op @ (Bin::AddWide | Bin::AddWrap), a, b) => (*op == Bin::AddWide, *a, *b),
            _ => continue,
        };
        let width = design.nodes[a].ty.width();
        let mut chains = if one[b] || one[a] {
            let (x, y) = if one[b] { (a, b) } else { (b, a) };
            inventory.chains(width, wide, x, y, Entry::One)
        } else {
            Vec::new()
        };
        // Both input orders have the same logical sum but not necessarily
        // the same physical connectivity. Keep each order as one chain.
        for chain in inventory.chains(width, wide, a, b, Entry::Pair) {
            let swapped = a != b && inventory.remaining >= chain.segments.len();
            if swapped {
                inventory.remaining -= chain.segments.len();
                let reverse = Chain {
                    operand: b,
                    other: a,
                    segments: chain.segments.clone(),
                };
                chains.extend([chain, reverse]);
            } else {
                chains.push(chain);
            }
        }
        if !chains.is_empty() {
            choices.push((id, chains));
        }
    }
    // Enumerate the original combinations first. Adding another digit to
    // the mixed-radix counter earlier could silently displace a prior plan.
    let mut results = Vec::new();
    let (used, failure) = visit(&choices, 0, false, &mut results, &mut lower);
    let ordinary_error = match lower(&Plan::new()) {
        Ok(ordinary) => {
            results.extend(ordinary);
            None
        }
        Err(reason) => Some(reason),
    };
    let exhausted = inventory.remaining == 0;
    if !exhausted
        && used < MAX_PLANS
        && inventory
            .shapes
            .iter()
            .any(|s| !s.pair && s.initial.is_none())
    {
        // Spend only the remaining segment and plan budgets. Put the new
        // choices first in this pass so independent increments can coexist.
        let mut extended = false;
        for (id, node) in design.nodes.iter().enumerate() {
            if inventory.remaining == 0 {
                break;
            }
            let Op::Binary(op @ (Bin::AddWide | Bin::AddWrap), a, b) = node.op else {
                continue;
            };
            if !(one[a] || one[b]) {
                continue;
            }
            let (x, y) = if one[b] { (a, b) } else { (b, a) };
            let width = design.nodes[x].ty.width();
            let mut extra = inventory.chains(width, op == Bin::AddWide, x, y, Entry::LowBit);
            if !extra.is_empty() {
                extended = true;
                match choices.binary_search_by_key(&id, |(n, _)| *n) {
                    Ok(i) => {
                        extra.append(&mut choices[i].1);
                        choices[i].1 = extra;
                    }
                    Err(i) => choices.insert(i, (id, extra)),
                }
            }
        }
        if extended {
            let _ = visit(&choices, used, true, &mut results, &mut lower);
        }
    }
    if let Some(reason) = ordinary_error.filter(|_| results.is_empty()) {
        if exhausted {
            return Err(format!(
                "adder search budget exhausted; ordinary cover: {reason}"
            ));
        }
        if inventory.remaining == 0 {
            return Err(format!(
                "{}; carry entry search budget exhausted",
                failure.unwrap_or(reason)
            ));
        }
        return Err(failure.unwrap_or(reason));
    }
    Ok(results)
}

// Each digit picks a chain or the unchanged gate decomposition. The all-gate
// plan terminates both walks and is lowered exactly once by the caller.
fn visit(
    choices: &[(Id, Vec<Chain>)],
    mut attempts: usize,
    split: bool,
    results: &mut Vec<(String, Circuit)>,
    lower: &mut impl FnMut(&Plan<'_>) -> Result<Vec<(String, Circuit)>, String>,
) -> (usize, Option<String>) {
    let mut failure = None;
    let mut indices = vec![0; choices.len()];
    while attempts < MAX_PLANS {
        let selection = choices
            .iter()
            .zip(&indices)
            .filter_map(|((id, options), &i)| options.get(i).map(|option| (*id, option)))
            .collect::<Plan<'_>>();
        if selection.is_empty() {
            break;
        }
        if !split || selection.values().any(|chain| chain.split()) {
            let label = if split { "adder-ci" } else { "adder" };
            match lower(&selection) {
                Ok(covers) => {
                    for (name, circuit) in covers {
                        if circuit
                            .cells
                            .iter()
                            .any(|cell| cell.kind.starts_with("adder:"))
                            && !results.iter().any(|(_, prior)| prior == &circuit)
                        {
                            results.push((format!("{label}-{attempts}-{name}"), circuit));
                        }
                    }
                }
                Err(reason) => {
                    failure.get_or_insert(reason);
                }
            }
            attempts += 1;
        }
        for (slot, (_, options)) in indices.iter_mut().zip(choices) {
            *slot += 1;
            if *slot <= options.len() {
                break;
            }
            *slot = 0;
        }
    }
    (attempts, failure)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserve_existing_attempts_and_the_ordinary_diagnostic() {
        let source = "module inc(in a:uint[3],out q:uint[3]) { drive q = a +% 1 }";
        let design = crate::compile("inc.xum", source, &Default::default()).unwrap();
        let mut modes = HashMap::from([("adder:2:a:in:sum", 1)]);
        let mut attempts = Vec::new();
        let error = covers(&design, &HashMap::new(), &modes, |plan| {
            attempts.push(plan.values().next().map(|chain| chain.split()));
            Err(if plan.is_empty() { "original" } else { "split" }.into())
        })
        .unwrap_err();
        assert_eq!(attempts, [None, Some(true)]);
        assert_eq!(error, "original");

        modes.insert("adder:3:a:1:sum", 1);
        attempts.clear();
        let error = covers(&design, &HashMap::new(), &modes, |plan| {
            attempts.push(plan.values().next().map(|chain| chain.split()));
            Err(if plan.is_empty() { "ordinary" } else { "first" }.into())
        })
        .unwrap_err();
        assert_eq!(attempts, [Some(false), None, Some(true)]);
        assert_eq!(error, "first");
    }
}
