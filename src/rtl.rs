//! Direct RTL output for one checked hardware definition, including its child instances.
mod clocks;
mod names;
mod verilog;

use crate::ir::{Bin, Design, Edge, Id, Op, Role, Signal};
use crate::{Error, Result, Span};
use names::{ident, source_path};
use std::fmt::Write;

/// Emit a standalone module. Use Build::rtl for all definitions of a project.
pub fn emit(d: &Design, target: &str, comments: bool) -> Result<String> {
    standalone(d, target, comments, false)
}

/// Permit behavioral RTL for dual-edge updates. Never use this path for synthesis.
pub fn emit_sim(d: &Design, target: &str, comments: bool) -> Result<String> {
    standalone(d, target, comments, true)
}

fn standalone(d: &Design, target: &str, comments: bool, simulation: bool) -> Result<String> {
    // A caller without its children would leave unresolved modules. The
    // execution graph instead contains qualified slots and loses call sites.
    if !d.instances.is_empty() || d.signals.iter().any(|s| s.name.contains('.')) {
        return Err(Error::new(
            d.at,
            "E_TARGET",
            "use Build::rtl to emit a complete project",
        ));
    }
    emit_definition(d, &d.module, target, comments, simulation)
}

/// The top retains its XDL name. Each child is emitted once per specialization.
pub(crate) fn emit_definition(
    d: &Design,
    symbol: &str,
    target: &str,
    comments: bool,
    simulation: bool,
) -> Result<String> {
    if !matches!(target, "sv" | "v") {
        return Err(Error::new(
            d.at,
            "E_TARGET",
            format!("unsupported RTL target {target}"),
        ));
    }
    if !simulation {
        if let Some(domain) = d.domains.values().find(|d| d.edge == Edge::Both) {
            return Err(Error::new(
                domain.at,
                "E_TARGET",
                "dual-edge update requires --sim-rtl (behavioral simulation only)",
            ));
        }
    }
    let mut rtl = Rtl {
        text: String::new(),
        comments,
        aliases: (target == "v").then(|| vec![None; d.nodes.len()]),
    };
    rtl.header(d, symbol);
    if target == "v" {
        rtl.verilog_wires(d);
    } else {
        for s in &d.signals {
            if let Role::Let { bind } = s.role {
                write!(rtl.text, "    wire {} = ", decl(&s.name, s.ty.width())).unwrap();
                rtl.expression(d, bind);
                rtl.text.push(';');
                rtl.end_line(s.at);
            }
        }
    }
    rtl.instances(d);
    if let Some(latch) = &d.latch {
        rtl.latches(d, latch);
    } else {
        for s in &d.signals {
            if let Role::Output { drive } = s.role {
                rtl.assign(d, s, drive);
            }
        }
        rtl.registers(d);
    }
    rtl.text.push_str("endmodule\n");
    Ok(rtl.text)
}

fn decl(name: &str, width: usize) -> String {
    match width {
        1 => ident(name).into_owned(),
        _ => format!("[{}:0] {}", width - 1, ident(name)),
    }
}

struct Rtl {
    text: String,
    comments: bool,
    aliases: Option<Vec<Option<String>>>,
}

impl Rtl {
    fn end_line(&mut self, at: Span) {
        if self.comments {
            write!(self.text, "  // xdl:{}:{}", at.line, at.column).unwrap();
        }
        self.text.push('\n');
    }

    fn header(&mut self, d: &Design, symbol: &str) {
        write!(self.text, "module {}(", ident(symbol)).unwrap();
        if self.comments && !d.source.is_empty() {
            writeln!(
                self.text,
                "  // xdl:{}:{}:{}",
                source_path(&d.source),
                d.at.line,
                d.at.column
            )
            .unwrap();
        } else {
            self.end_line(d.at);
        }
        let mut ports = d
            .signals
            .iter()
            .filter_map(|s| match s.role {
                Role::Input => Some(("input wire", s)),
                Role::Output { .. } if d.latch.is_some() => Some(("output reg", s)),
                Role::Output { .. } => Some(("output wire", s)),
                _ => None,
            })
            .peekable();
        while let Some((direction, s)) = ports.next() {
            write!(self.text, "    {direction} {}", decl(&s.name, s.ty.width())).unwrap();
            if ports.peek().is_some() {
                self.text.push(',');
            }
            self.end_line(s.at);
        }
        self.text.push_str(");\n");
        for s in &d.signals {
            match s.role {
                Role::Reg { .. } => {
                    write!(self.text, "    reg {};", decl(&s.name, s.ty.width())).unwrap();
                    self.end_line(s.at);
                }
                Role::SyncLevel { .. } => self.declare_level(s),
                // Even a let or a width-fixing wire can read an instance output.
                Role::InstanceOutput => {
                    write!(self.text, "    wire {};", decl(&s.name, s.ty.width())).unwrap();
                    self.end_line(s.at);
                }
                _ => {}
            }
        }
    }

    fn instances(&mut self, d: &Design) {
        for instance in &d.instances {
            write!(
                self.text,
                "    {} {}(",
                ident(&instance.definition),
                ident(&instance.name)
            )
            .unwrap();
            let mut sep = "";
            for (port, control) in &instance.controls {
                write!(self.text, "{sep}.{}({})", ident(port), ident(control)).unwrap();
                sep = ", ";
            }
            for (port, &id) in &instance.inputs {
                write!(self.text, "{sep}.{}(", ident(port)).unwrap();
                self.expression(d, id);
                self.text.push(')');
                sep = ", ";
            }
            for (port, wire) in &instance.outputs {
                write!(self.text, "{sep}.{}({})", ident(port), ident(wire)).unwrap();
                sep = ", ";
            }
            self.text.push_str(");");
            self.end_line(instance.at);
        }
    }

    fn assign(&mut self, d: &Design, s: &Signal, value: Id) {
        write!(self.text, "    assign {} = ", ident(&s.name)).unwrap();
        self.expression_line(d, value);
    }

    fn expression_line(&mut self, d: &Design, value: Id) {
        self.expression(d, value);
        self.text.push(';');
        self.end_line(d.nodes[value].at);
    }

    fn expression(&mut self, d: &Design, id: Id) {
        let node = &d.nodes[id];
        let width = node.ty.width();
        // Preserve XDL's result width before any surrounding operation can
        // change the evaluation width, e.g. wrapping add inside widening add.
        if let Some(aliases) = &self.aliases {
            if let Some(name) = &aliases[id] {
                self.text.push_str(name);
                return;
            }
        } else if verilog::sized_op(node).is_some() {
            write!(self.text, "{width}'").unwrap();
        }
        match &node.op {
            Op::Ref(name) => self.text.push_str(&ident(name)),
            Op::Const(value) => write!(self.text, "{width}'d{value}").unwrap(),
            Op::Not(arg) => {
                // Keep a width cast distinct from its size expression. Some
                // SV parsers otherwise read !1'(x) as a zero-width cast.
                let cast = self.aliases.is_none() && matches!(d.nodes[*arg].op, Op::Slice { .. });
                self.text.push_str(if cast { "(!(" } else { "(!" });
                self.expression(d, *arg);
                self.text.push_str(if cast { "))" } else { ")" });
            }
            Op::Mux(cond, yes, no) => {
                self.text.push('(');
                self.expression(d, *cond);
                self.text.push_str(" ? ");
                self.expression(d, *yes);
                self.text.push_str(" : ");
                self.expression(d, *no);
                self.text.push(')');
            }
            Op::Slice { value, low } => {
                self.text.push('(');
                self.expression(d, *value);
                write!(self.text, " >> {low})").unwrap();
            }
            Op::Binary(op, l, r) => {
                let cat = *op == Bin::Cat;
                self.text.push(if cat { '{' } else { '(' });
                self.expression(d, *l);
                self.text.push_str(match op {
                    Bin::AddWrap | Bin::AddWide => " + ",
                    Bin::SubWrap => " - ",
                    Bin::And => " & ",
                    Bin::Or => " | ",
                    Bin::Xor => " ^ ",
                    Bin::Eq => " == ",
                    Bin::Ne => " != ",
                    Bin::Lt => " < ",
                    Bin::Le => " <= ",
                    Bin::Gt => " > ",
                    Bin::Ge => " >= ",
                    Bin::Cat => ", ",
                });
                self.expression(d, *r);
                self.text.push(if cat { '}' } else { ')' });
            }
        }
    }
}

#[cfg(test)]
mod tests;
