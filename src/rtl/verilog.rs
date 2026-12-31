//! Verilog-2001 has no size casts. A temporary wire fixes the width of
//! every arithmetic result and slice before its parent can consume it.
use super::{Rtl, Site};
use crate::ir::{Bin, Design, Id, Node, Op, Role, Type};
use std::collections::HashMap;

pub(super) fn sized_op(node: &Node) -> Option<&'static str> {
    Some(match node.op {
        Op::Binary(Bin::AddWrap, ..) => "add",
        Op::Binary(Bin::SubWrap, ..) => "sub",
        Op::Binary(Bin::AddWide, ..) => "add_wide",
        Op::Binary(Bin::UMul, ..) => "umul",
        Op::Binary(Bin::SMul, ..) => "smul",
        Op::Slice { .. } if node.ty == Type::Bit => "bit",
        Op::Slice { .. } => "slice",
        _ => return None,
    })
}

// Walk the graph once in reverse topological order. Shared subexpressions
// inherit one consumer's name; assignment roots keep their original name.
fn destinations<'a>(d: &'a Design, pins: &'a [(Id, String)]) -> Vec<Option<&'a str>> {
    let mut owners = vec![None; d.nodes.len()];
    for s in &d.signals {
        let owner = Some(s.name.as_str());
        match s.role {
            Role::Let { bind } => owners[bind] = owner,
            Role::Output { drive } => owners[drive] = owner,
            Role::Reg { reset, next } => {
                if let Some(reset) = reset {
                    owners[reset] = owner;
                }
                owners[next] = owner;
            }
            _ => {}
        }
    }
    for (id, pin) in pins {
        owners[*id].get_or_insert(pin);
    }
    for (id, node) in d.nodes.iter().enumerate().rev() {
        let Some(name) = owners[id] else { continue };
        let mut mark = |arg: usize| {
            owners[arg].get_or_insert(name);
        };
        match node.op {
            Op::Ref(_) | Op::Const(_) => {}
            Op::Not(arg) | Op::Slice { value: arg, .. } => mark(arg),
            Op::Binary(_, left, right) => {
                mark(left);
                mark(right);
            }
            Op::Mux(cond, yes, no) => {
                mark(cond);
                mark(yes);
                mark(no);
            }
        }
    }
    owners
}

impl Rtl {
    pub(super) fn verilog_wires(&mut self, d: &Design) {
        use std::fmt::Write;

        // Declare all user signals before their first use by a temporary.
        for s in &d.signals {
            if matches!(s.role, Role::Let { .. }) {
                self.text.push_str("    wire ");
                self.declaration(s);
                self.text.push(';');
                self.end_line(s.at);
            }
        }
        // Port expressions are consumers too. A nested wrap must truncate
        // before widening, even when there is no Xumi let between the two.
        let mut pins = Vec::new();
        for instance in &d.instances {
            for (port, &id) in &instance.inputs {
                pins.push((id, format!("{}${port}", instance.name)));
            }
        }
        for m in &d.memories {
            for (pin, id) in super::memory::pins(m) {
                let role = if pin == "data" { "wdata" } else { pin };
                pins.push((id, format!("{}${role}", m.name)));
            }
        }
        let mut counts = HashMap::new();
        for (id, owner) in destinations(d, &pins).into_iter().enumerate() {
            let node = &d.nodes[id];
            let (Some(owner), Some(op)) = (owner, sized_op(node)) else {
                continue;
            };
            let count = counts.entry((owner, op)).or_insert(0);
            *count += 1;
            let mut name = format!("{owner}${op}");
            if *count > 1 {
                write!(name, "${count}").unwrap();
            }
            self.text.push_str("    wire ");
            self.width(node.ty.width());
            self.name(&name, || Site::Generated(node.at, node.ty.width(), op));
            self.text.push_str(" = ");
            self.expression(d, id);
            self.text.push(';');
            self.end_line(node.at);
            self.aliases.as_mut().unwrap()[id] = Some(name);
        }
        for s in &d.signals {
            if let Role::Let { bind } = s.role {
                self.assign(d, s, bind);
            }
        }
    }
}
