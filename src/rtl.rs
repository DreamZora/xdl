//! Direct RTL output from a checked, single-module hardware graph.
mod names;
mod verilog;

use crate::ir::{Bin, Design, Domain, Id, Op, ResetMode, Role, Signal};
use crate::{Error, Result, Span};
use names::{ident, source_path};
use std::fmt::Write;

pub fn emit(d: &Design, target: &str, comments: bool) -> Result<String> {
    if !matches!(target, "sv" | "v") {
        return Err(Error::new(
            d.at,
            "E_TARGET",
            format!("unsupported RTL target {target}"),
        ));
    }
    if let Some(domain) = d.domains.values().nth(1) {
        return Err(Error::new(
            domain.at,
            "E_TARGET",
            "multiple clock domains require --emit ir",
        ));
    }
    for domain in d.domains.values() {
        if domain.mode != ResetMode::Sync {
            return Err(Error::new(
                domain.at,
                "E_TARGET",
                "only synchronous reset is supported in RTL",
            ));
        }
    }
    for s in &d.signals {
        if matches!(s.role, Role::SyncLevel { .. }) {
            return Err(Error::new(
                s.at,
                "E_TARGET",
                "sync_level requires --emit ir",
            ));
        }
    }
    let mut rtl = Rtl {
        text: String::new(),
        comments,
        aliases: (target == "v").then(|| vec![None; d.nodes.len()]),
    };
    rtl.header(d);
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
    for s in &d.signals {
        if let Role::Output { drive } = s.role {
            rtl.assign(d, s, drive, false);
        }
    }
    if let Some(domain) = d.domains.values().next() {
        rtl.registers(d, domain);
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

    fn header(&mut self, d: &Design) {
        write!(self.text, "module {}(", ident(&d.module)).unwrap();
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
                Role::Input => Some(("input", s)),
                Role::Output { .. } => Some(("output", s)),
                _ => None,
            })
            .peekable();
        while let Some((direction, s)) = ports.next() {
            write!(
                self.text,
                "    {direction} wire {}",
                decl(&s.name, s.ty.width())
            )
            .unwrap();
            if ports.peek().is_some() {
                self.text.push(',');
            }
            self.end_line(s.at);
        }
        self.text.push_str(");\n");
        for s in &d.signals {
            if matches!(s.role, Role::Reg { .. }) {
                write!(self.text, "    reg {};", decl(&s.name, s.ty.width())).unwrap();
                self.end_line(s.at);
            }
        }
    }

    fn assign(&mut self, d: &Design, s: &Signal, value: Id, sequential: bool) {
        let name = ident(&s.name);
        if sequential {
            write!(self.text, "            {name} <= ").unwrap();
        } else {
            write!(self.text, "    assign {name} = ").unwrap();
        }
        self.expression(d, value);
        self.text.push(';');
        self.end_line(d.nodes[value].at);
    }

    fn registers(&mut self, d: &Design, domain: &Domain) {
        if !d.signals.iter().any(|s| matches!(s.role, Role::Reg { .. })) {
            return;
        }
        let edge = if domain.rising { "posedge" } else { "negedge" };
        let invert = if domain.active_high { "" } else { "!" };
        write!(
            self.text,
            "    always @({edge} {}) begin",
            ident(&domain.clock)
        )
        .unwrap();
        self.end_line(domain.at);
        writeln!(
            self.text,
            "        if ({invert}{}) begin",
            ident(&domain.reset)
        )
        .unwrap();
        for s in &d.signals {
            if let Role::Reg { reset, .. } = s.role {
                self.assign(d, s, reset, true);
            }
        }
        self.text.push_str("        end else begin\n");
        for s in &d.signals {
            if let Role::Reg { next, .. } = s.role {
                self.assign(d, s, next, true);
            }
        }
        self.text.push_str("        end\n    end\n");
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
                self.text.push_str("(!");
                self.expression(d, *arg);
                self.text.push(')');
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
