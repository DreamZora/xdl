//! Bind wires and widths once. The checked graph remains the source of names,
//! port order and spans. Execution slots are private to this exact graph.
use super::{check_width, storage, Bin, Design, Error, Id, Op, Result, Role};
use std::collections::HashMap;

#[derive(Clone, Copy, Debug)]
pub(super) enum Instruction {
    Copy(Id),
    // None reads the result register. Now depends on its address slot.
    Read(usize, Option<Id>),
    Not(Id),
    Mux(Id, Id, Id),
    Slice(Id, usize, usize),
    // Select the operation during lowering so the hot loop dispatches once.
    // Widths here describe the result (including AddWide's unknown mask).
    AddWrap(Id, Id, usize),
    SubWrap(Id, Id, usize),
    AddWide(Id, Id, usize),
    And(Id, Id),
    Or(Id, Id, usize),
    Xor(Id, Id),
    Eq(Id, Id),
    Ne(Id, Id),
    Lt(Id, Id),
    Le(Id, Id),
    Gt(Id, Id),
    Ge(Id, Id),
    // Concatenation shifts by the width of the right operand.
    Cat(Id, Id, usize),
    UMul(Id, Id, usize),
    // Signed products need both sign positions. check_width limits each
    // to 2^20 bits, so the two widths fit in a single 64-bit word.
    SMul(Id, Id, u32, u32),
}

impl Instruction {
    // Choose the operation and widths once. A fragment keeps its operands
    // local until expansion; one-shot compilation binds straight to slots.
    pub(super) fn lower(design: &Design, id: Id, slot: impl Fn(Id) -> Id) -> Self {
        let node = &design.nodes[id];
        let width = node.ty.width();
        match &node.op {
            Op::Ref(_) | Op::Const(_) => unreachable!("wired at link time"),
            Op::Not(a) => Instruction::Not(slot(*a)),
            Op::Mux(c, a, b) => Instruction::Mux(slot(*c), slot(*a), slot(*b)),
            Op::Slice { value, low } => Instruction::Slice(slot(*value), *low, width),
            Op::Binary(kind, a, b) => {
                let (left, right) = (slot(*a), slot(*b));
                match kind {
                    Bin::AddWrap => Instruction::AddWrap(left, right, width),
                    Bin::SubWrap => Instruction::SubWrap(left, right, width),
                    Bin::AddWide => Instruction::AddWide(left, right, width),
                    Bin::UMul => Instruction::UMul(left, right, width),
                    Bin::SMul => Instruction::SMul(
                        left,
                        right,
                        design.nodes[*a].ty.width() as u32,
                        design.nodes[*b].ty.width() as u32,
                    ),
                    Bin::And => Instruction::And(left, right),
                    Bin::Or => Instruction::Or(left, right, width),
                    Bin::Xor => Instruction::Xor(left, right),
                    Bin::Eq => Instruction::Eq(left, right),
                    Bin::Ne => Instruction::Ne(left, right),
                    Bin::Lt => Instruction::Lt(left, right),
                    Bin::Le => Instruction::Le(left, right),
                    Bin::Gt => Instruction::Gt(left, right),
                    Bin::Ge => Instruction::Ge(left, right),
                    Bin::Cat => Instruction::Cat(left, right, design.nodes[*b].ty.width()),
                }
            }
        }
    }

    pub(super) fn relocate(mut self, ids: &[Id]) -> Self {
        use Instruction::*;
        match &mut self {
            Not(a) | Slice(a, ..) => *a = ids[*a],
            Mux(c, a, b) => {
                *c = ids[*c];
                *a = ids[*a];
                *b = ids[*b];
            }
            AddWide(a, b, _)
            | AddWrap(a, b, _)
            | SubWrap(a, b, _)
            | UMul(a, b, _)
            | SMul(a, b, ..)
            | Cat(a, b, _)
            | And(a, b)
            | Or(a, b, _)
            | Xor(a, b)
            | Eq(a, b)
            | Ne(a, b)
            | Lt(a, b)
            | Le(a, b)
            | Gt(a, b)
            | Ge(a, b) => {
                *a = ids[*a];
                *b = ids[*b];
            }
            Read(..) | Copy(..) => unreachable!("allocated at link time"),
        }
        self
    }
}

#[derive(Clone, Debug)]
pub(super) struct Program {
    pub code: Vec<Instruction>,
    pub nodes: Vec<Id>,
    pub constants: Vec<Id>,
    // Instruction results, constants, inputs, finally mutable state.
    pub external: usize,
    pub slots: usize,
}

impl Program {
    pub(super) fn compile(design: &Design, explicit: bool) -> Result<Self> {
        Self::assemble(design, explicit, None)
    }

    pub(super) fn assemble(
        design: &Design,
        explicit: bool,
        instructions: Option<Vec<(Id, Instruction)>>,
    ) -> Result<Self> {
        let mut linked = instructions.map(Vec::into_iter);
        if let Some(instance) = design.instances.first() {
            return Err(Error::new(
                instance.at,
                "E_TARGET",
                "hierarchical simulation requires Build::simulation_design()",
            ));
        }
        let n = design.nodes.len();
        let mut names = HashMap::with_capacity(design.signals.len());
        let mut snapshot = vec![false; n];
        for signal in &design.signals {
            match signal.role {
                Role::Let { bind } => {
                    names.insert(signal.name.as_str(), bind);
                }
                // An alias used for next must still observe the old register
                // bank, even in a cycle of direct register-to-register moves.
                Role::Reg { next, .. } if !explicit => snapshot[next] = true,
                Role::InstanceOutput => {
                    return Err(Error::new(signal.at, "E_IR", "unbound instance output"))
                }
                _ => (),
            }
        }
        // A generated collection may fan the same selection out to many
        // lanes. Only identical direct operands qualify, never just equal
        // values. Keep the hardware nodes and their probe spans intact.
        let mut selections = HashMap::new();
        let mut nodes = vec![0; n];
        let mut constants = Vec::new();
        let mut ops = design.memories.len();
        for (id, node) in design.nodes.iter().enumerate() {
            check_width(node)?;
            match node.op {
                Op::Const(_) => constants.push(id),
                Op::Ref(_) if !snapshot[id] => (),
                Op::Mux(c, a, b) => {
                    // Until the second pass, a mux maps to its first occurrence.
                    nodes[id] = match (
                        &design.nodes[c].op,
                        &design.nodes[a].op,
                        &design.nodes[b].op,
                    ) {
                        (Op::Ref(sel), Op::Ref(yes), Op::Ref(no)) => {
                            *selections.entry((node.ty, sel, yes, no)).or_insert(id)
                        }
                        _ => id,
                    };
                    ops += usize::from(nodes[id] == id);
                }
                _ => ops += 1,
            }
        }
        let external = ops + constants.len();
        let mut slots = external;
        for signal in storage(design, explicit) {
            // Tag input and register positions beyond the source node IDs.
            names.insert(signal.name.as_str(), n + slots);
            slots += 1;
        }

        for (i, &id) in constants.iter().enumerate() {
            nodes[id] = ops + i;
        }
        let mut code = Vec::with_capacity(ops);
        // Insert one read per port. Synchronous outputs are independent of
        // the address until the active edge. An asynchronous output must be
        // resampled after evaluating its address, before any consumers run.
        let mut reads = Vec::with_capacity(design.memories.len());
        for (index, memory) in design.memories.iter().enumerate() {
            let address =
                (memory.read.mode == crate::ir::ReadMode::Now).then_some(memory.read.address);
            reads.push((address, index));
        }
        reads.sort_unstable();
        let mut reads = reads.into_iter().peekable();
        for id in 0..=n {
            while let Some(&(address, index)) = reads.peek() {
                if address.is_some_and(|address| address >= id) {
                    break;
                }
                let name = &design.memories[index].read.name;
                names.insert(name.as_str(), n + code.len());
                code.push(Instruction::Read(index, address.map(|a| nodes[a])));
                reads.next();
            }
            let Some(node) = design.nodes.get(id) else {
                break;
            };
            let width = node.ty.width();
            let operation = match &node.op {
                Op::Const(_) => continue,
                Op::Ref(name) => {
                    let &target = names.get(name.as_str()).ok_or_else(|| {
                        Error::new(node.at, "E_IR", format!("unresolved reference {name}"))
                    })?;
                    let slot = if target >= n {
                        target - n
                    } else if target < id {
                        // A Build can combine public definition maps from
                        // different projects. Never alias slots of unequal
                        // sizes, even if both definitions were valid alone.
                        let bound = design.nodes[target].ty.width();
                        if bound != width {
                            return Err(Error::new(
                                node.at,
                                "E_IR",
                                format!(
                                    "reference {name} expects {width} bits, bound to {bound} bits"
                                ),
                            ));
                        }
                        nodes[target]
                    } else {
                        return Err(Error::new(node.at, "E_IR", "forward wire reference"));
                    };
                    if !snapshot[id] {
                        nodes[id] = slot;
                        continue;
                    }
                    Instruction::Copy(slot)
                }
                Op::Mux(..) if nodes[id] != id => {
                    if let Some(ops) = &mut linked {
                        let (dest, _) = ops.next().expect("missing fragment mux");
                        debug_assert_eq!(dest, id);
                    }
                    nodes[id] = nodes[nodes[id]];
                    continue;
                }
                _ => match &mut linked {
                    Some(ops) => {
                        let (dest, op) = ops.next().expect("missing fragment instruction");
                        debug_assert_eq!(dest, id);
                        op.relocate(&nodes)
                    }
                    None => Instruction::lower(design, id, |a| nodes[a]),
                },
            };
            nodes[id] = code.len();
            code.push(operation);
        }
        if let Some((_, index)) = reads.next() {
            return Err(Error::new(
                design.memories[index].read.at,
                "E_IR",
                "invalid memory read address",
            ));
        }
        debug_assert_eq!(code.len(), ops);
        debug_assert!(linked.is_none_or(|ops| ops.as_slice().is_empty()));
        Ok(Self {
            code,
            nodes,
            constants,
            external,
            slots,
        })
    }
}
