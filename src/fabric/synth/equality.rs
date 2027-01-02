//! Prove a proposed factorization before substituting it for a word equality.
//! Inputs 0..width are operand bits, subsequent inputs are earlier gates.
//! No physical wire, placement guess or bit order is trusted here.
use super::{bus, Cell, Network, Word};
use crate::ir::{Bin, Design, Id, Op};

pub(in crate::fabric) struct Step<'a> {
    pub kind: &'a str,
    pub inputs: Vec<usize>,
}

pub(in crate::fabric) struct Plan {
    pub(super) id: Id,
    operand: Id,
    cells: Vec<Cell>,
}

impl Plan {
    pub(in crate::fabric) fn check(design: &Design, id: Id, tree: Vec<Step<'_>>) -> Option<Self> {
        let Op::Binary(Bin::Eq, a, b) = design.nodes[id].op else {
            return None;
        };
        let (operand, key) = match (&design.nodes[a].op, &design.nodes[b].op) {
            (Op::Const(key), _) => (b, key),
            (_, Op::Const(key)) => (a, key),
            _ => return None,
        };
        let width = design.nodes[operand].ty.width();
        let mut used = vec![false; width];
        let mut cells = Vec::with_capacity(tree.len());
        for (index, step) in tree.into_iter().enumerate() {
            // A child is one exactly when all its leaves agree with the
            // literal. A direct leaf must instead equal its own key bit.
            let rows = 1usize.checked_shl(step.inputs.len().try_into().ok()?)?;
            let mut row = 0;
            for (pin, &input) in step.inputs.iter().enumerate() {
                if std::mem::replace(used.get_mut(input)?, true) {
                    return None;
                }
                row |= usize::from(input >= width || key.bit(input as u64)) << pin;
            }
            let params = if step.kind == "lut" {
                let mut bits = vec![0; rows];
                bits[row] = 1;
                bits
            } else {
                let bits = step.kind.strip_prefix("truth:")?;
                if bits.len() != rows
                    || !bits
                        .bytes()
                        .enumerate()
                        .all(|(i, bit)| bit == b'0' + u8::from(i == row))
                {
                    return None;
                }
                Vec::new()
            };
            cells.push(Cell {
                name: format!("$eq{id}_{index}"),
                kind: step.kind.into(),
                inputs: bus("I", &step.inputs).collect(),
                params,
                ..Cell::default()
            });
            used.push(false);
        }
        // Every bit and every intermediate result belongs to the root once.
        used.pop()?;
        (!cells.is_empty() && used.into_iter().all(|bit| bit)).then_some(Self {
            id,
            operand,
            cells,
        })
    }

    pub(super) fn work(&self) -> usize {
        self.cells
            .iter()
            .map(|c| c.inputs.len() + c.params.len())
            .sum()
    }

    pub(super) fn emit(&self, values: &[Word], logic: &mut Network) -> Word {
        let mut nets = values[self.operand].clone();
        for mut cell in self.cells.iter().cloned() {
            for input in cell.inputs.values_mut() {
                *input = nets[*input];
            }
            let output = logic.net();
            cell.outputs.insert("O".into(), output);
            logic.cells.push(cell);
            nets.push(output);
        }
        vec![nets.pop().expect("nonempty equality tree")]
    }
}
