//! Prove the low address bits of a registered narrow read from the actual
//! selection cone. No part of the proof depends on signal or device spelling.
use crate::ir::{Design, Id, Op, Role, Signal};
use std::collections::HashMap;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) struct Read {
    pub input: Id,
    pub width: usize,
}

// A subtree returns one lane from a contiguous span of a single read word.
// Its register's low log2(lanes) bits choose the lane, zero for the low end.
#[derive(Clone, Copy)]
struct Span<'a> {
    bank: usize,
    low: usize,
    lanes: usize,
    register: Option<&'a str>,
}

struct Graph<'a> {
    design: &'a Design,
    signals: HashMap<&'a str, &'a Signal>,
    origin: Vec<Id>,
}

impl<'a> Graph<'a> {
    fn op(&self, id: Id) -> &'a Op {
        &self.design.nodes[self.origin[id]].op
    }

    fn reference(&self, id: Id) -> Option<&'a str> {
        match self.op(id) {
            Op::Ref(name) => Some(name),
            _ => None,
        }
    }

    fn span(&self, id: Id, spans: &[Option<Span<'a>>]) -> Option<Span<'a>> {
        let width = self.design.nodes[id].ty.width();
        match *self.op(id) {
            Op::Slice { value, low } => {
                let Role::Memory { index } = self.signals.get(self.reference(value)?)?.role else {
                    return None;
                };
                Some(Span {
                    bank: index,
                    low,
                    lanes: 1,
                    register: None,
                })
            }
            Op::Mux(c, t, f) => {
                let lo = spans[self.origin[f]]?;
                let hi = spans[self.origin[t]]?;
                if lo.bank != hi.bank
                    || lo.register != hi.register
                    || lo.lanes != hi.lanes
                    || lo.low + lo.lanes * width != hi.low
                {
                    return None;
                }
                // Order is significant: the first level selects adjacent
                // slices with bit zero, then bit one, and so on.
                let reg = match *self.op(c) {
                    Op::Slice { value, low } if low == lo.lanes.ilog2() as usize => {
                        self.reference(value)?
                    }
                    Op::Ref(_) if lo.lanes == 1 => self.reference(c)?,
                    _ => return None,
                };
                if lo.register.is_some_and(|previous| previous != reg) {
                    return None;
                }
                Some(Span {
                    register: Some(reg),
                    lanes: lo.lanes * 2,
                    ..lo
                })
            }
            _ => None,
        }
    }

    fn lockstep(&self, span: Span<'a>, width: usize) -> Option<Read> {
        let m = &self.design.memories[span.bank];
        if span.low != 0 || width * span.lanes != m.width {
            return None;
        }
        let reg = *self.signals.get(span.register?)?;
        if reg.domain.as_deref() != Some(m.read.domain.as_str())
            || reg.ty.width() != span.lanes.ilog2() as usize
        {
            return None;
        }
        let Role::Reg { next, .. } = reg.role else {
            return None;
        };
        let input = if let Some(enable) = m.read.enable {
            let Op::Mux(gate, update, held) = *self.op(next) else {
                return None;
            };
            if self.reference(held) != Some(reg.name.as_str())
                || (self.origin[gate] != self.origin[enable]
                    && !matches!((self.op(gate), self.op(enable)), (Op::Ref(a), Op::Ref(b)) if a == b))
            {
                return None;
            }
            update
        } else {
            next
        };
        Some(Read { input, width })
    }
}

pub(super) fn find(design: &Design, bindings: &HashMap<&str, Id>) -> Vec<Option<Read>> {
    let mut graph = Graph {
        design,
        signals: design
            .signals
            .iter()
            .map(|s| (s.name.as_str(), s))
            .collect(),
        origin: Vec::with_capacity(design.nodes.len()),
    };
    let mut spans = Vec::with_capacity(design.nodes.len());
    for (id, node) in design.nodes.iter().enumerate() {
        let origin = match &node.op {
            Op::Ref(name) => bindings
                .get(name.as_str())
                .map_or(id, |&bind| graph.origin[bind]),
            _ => id,
        };
        graph.origin.push(origin);
        spans.push(graph.span(id, &spans));
    }

    // Walk backwards from every observable/control use, cutting only at
    // proven, complete mux trees. Reaching a raw read by *any* other path
    // forbids replacing it, including a tap of one intermediate sub-tree.
    let mut reads = vec![None; design.memories.len()];
    let mut blocked = vec![false; reads.len()];
    let mut needed = vec![false; design.nodes.len()];
    for s in &design.signals {
        match &s.role {
            Role::Output { drive } => needed[*drive] = true,
            Role::Reg { next, reset } => {
                needed[*next] = true;
                if let Some(id) = reset {
                    needed[*id] = true;
                }
            }
            Role::SyncLevel { source, .. } => match graph.signals[source.as_str()].role {
                Role::Let { bind } => needed[bind] = true,
                Role::Memory { index } => blocked[index] = true,
                _ => (),
            },
            _ => (),
        }
    }
    for m in &design.memories {
        needed[m.read.address] = true;
        if let Some(id) = m.read.enable {
            needed[id] = true;
        }
        if let Some(w) = &m.write {
            needed[w.enable] = true;
            needed[w.address] = true;
            needed[w.data] = true;
            if let Some(id) = w.mask {
                needed[id] = true;
            }
        }
    }
    for (id, node) in design.nodes.iter().enumerate().rev() {
        if !needed[id] {
            continue;
        }
        if let Some(span) = spans[id] {
            if let Some(read) = graph.lockstep(span, node.ty.width()) {
                let previous = reads[span.bank].replace(read);
                blocked[span.bank] |= previous.is_some_and(|old| old != read);
                continue;
            }
        }
        if let Op::Ref(name) = &node.op {
            match graph.signals[name.as_str()].role {
                Role::Let { bind } => needed[bind] = true,
                Role::Memory { index } => blocked[index] = true,
                _ => (),
            }
        }
        for input in node.op.operands() {
            needed[input] = true;
        }
    }
    for (read, denied) in reads.iter_mut().zip(blocked) {
        if denied {
            *read = None;
        }
    }
    reads
}
