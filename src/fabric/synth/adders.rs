//! Word-level adder covers. Segment selection is independent of placement:
//! both internal carries and an exported final carry are real routed nets.
use super::{bus, Cell, Circuit, Network, Word};
use crate::fabric::description::adder::Shape;
use crate::ir::{Bin, Design, Id, Op};
use std::collections::{BTreeMap, HashMap};

const MAX_PLANS: usize = 16;

pub(super) struct Chain {
    operand: Id,
    other: Id,
    segments: Vec<Shape>,
}

impl Chain {
    pub fn emit(&self, id: Id, wide: bool, values: &[Word], logic: &mut Network) -> Word {
        let mut word = Vec::with_capacity(values[self.operand].len() + usize::from(wide));
        let mut carry = None;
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
    fn chains(&mut self, width: usize, wide: bool, a: Id, b: Id, increment: bool) -> Vec<Chain> {
        let mut paths = Vec::new();
        let mut stack: Vec<(usize, usize)> = Vec::new();
        let mut offset = 0;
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
                || shape.initial != (offset == 0).then_some(increment)
                || shape.pair == increment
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
            inventory.chains(width, wide, x, y, true)
        } else {
            Vec::new()
        };
        // Both input orders have the same logical sum but not necessarily
        // the same physical connectivity. Keep each order as one chain.
        for chain in inventory.chains(width, wide, a, b, false) {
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
    // Try mixed covers as well: two independent expressions may compete
    // for one chain. Search can still fall back to the original gate cover.
    let mut results = Vec::new();
    let mut failure = None;
    let mut indices = vec![0; choices.len()];
    for index in 0..MAX_PLANS {
        let selection = choices
            .iter()
            .zip(&indices)
            .filter_map(|((id, options), &i)| options.get(i).map(|option| (*id, option)))
            .collect::<Plan<'_>>();
        if selection.is_empty() {
            break;
        }
        match lower(&selection) {
            Ok(covers) => {
                for (name, circuit) in covers {
                    if circuit
                        .cells
                        .iter()
                        .any(|cell| cell.kind.starts_with("adder:"))
                        && !results.iter().any(|(_, prior)| prior == &circuit)
                    {
                        results.push((format!("adder-{index}-{name}"), circuit));
                    }
                }
            }
            Err(reason) => {
                failure.get_or_insert(reason);
            }
        }
        let mut done = true;
        for (slot, (_, options)) in indices.iter_mut().zip(&choices) {
            *slot += 1;
            if *slot <= options.len() {
                done = false;
                break;
            }
            *slot = 0;
        }
        if done {
            break;
        }
    }
    match lower(&Plan::new()) {
        Ok(ordinary) => results.extend(ordinary),
        Err(reason) if results.is_empty() && inventory.remaining == 0 => {
            return Err(format!(
                "adder search budget exhausted; ordinary cover: {reason}"
            ));
        }
        Err(reason) if results.is_empty() => return Err(failure.unwrap_or(reason)),
        Err(_) => (),
    }
    Ok(results)
}
