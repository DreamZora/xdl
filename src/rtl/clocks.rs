//! A separate nonblocking update block per domain keeps coincident edges
//! independent of declaration order, including the first stage of sync_level.
use super::{ident, Rtl, Site};
use crate::ir::{Design, Domain, Edge, Id, Latch, ResetMode, Role, Signal};
use std::collections::BTreeMap;
use std::fmt::Write;

const ASYNC_REG: &str = r#"(* ASYNC_REG = "TRUE" *) reg"#;

pub(super) fn condition(signal: &str, high: bool) -> String {
    if high {
        signal.to_owned()
    } else {
        format!("!{signal}")
    }
}

fn assertion(signal: &str, high: bool) -> String {
    let edge = if high { "posedge" } else { "negedge" };
    format!("{edge} {signal}")
}

fn meta(s: &Signal) -> String {
    format!("xdl${}$meta", s.name)
}

impl Rtl {
    pub(super) fn declare_level(&mut self, s: &Signal) {
        write!(self.text, "    {ASYNC_REG} ").unwrap();
        self.name(&meta(s), || Site::Generated(s.at, 1, "sync_meta"));
        self.text.push(';');
        self.end_line(s.at);
        write!(self.text, "    {ASYNC_REG} ").unwrap();
        self.declaration(s);
        self.text.push(';');
        self.end_line(s.at);
    }

    fn update(&mut self, d: &Design, s: &Signal, value: Id, indent: &str) {
        write!(self.text, "{indent}{} <= ", ident(&s.name)).unwrap();
        self.expression_line(d, s, value);
    }

    pub(super) fn latches(&mut self, d: &Design, latch: &Latch) {
        self.text.push_str("    always @* begin");
        self.end_line(latch.at);
        let gate = condition(&ident(&latch.gate), latch.high);
        writeln!(self.text, "        if ({gate}) begin").unwrap();
        for s in &d.signals {
            if let Role::Output { drive } = s.role {
                self.update(d, s, drive, "            ");
            }
        }
        self.text.push_str("        end\n    end\n");
    }

    pub(super) fn registers(&mut self, d: &Design) {
        let mut groups: BTreeMap<&str, Vec<&Signal>> = BTreeMap::new();
        for s in &d.signals {
            if matches!(s.role, Role::Reg { .. } | Role::SyncLevel { .. }) {
                let owner = s.domain.as_deref().expect("checked register domain");
                groups.entry(owner).or_default().push(s);
            }
        }
        for (name, signals) in groups {
            self.domain(d, name, &d.domains[name], &signals);
        }
    }

    // External assertion sets both stages even if the clock is stopped.
    // Stage 1 is still high at the second release edge seen by the user flops.
    fn release(&mut self, name: &str, domain: &Domain, clock: &str, signal: &str) -> String {
        let chain = format!("xdl${name}$release");
        let reset = format!("xdl${name}$reset");
        let event = assertion(signal, domain.active_high);
        let active = condition(signal, domain.active_high);
        write!(self.text, "    {ASYNC_REG} [1:0] ").unwrap();
        self.name(&chain, || Site::Generated(domain.at, 2, "release"));
        self.text.push(';');
        self.end_line(domain.at);
        writeln!(self.text, "    always @({clock} or {event}) begin").unwrap();
        writeln!(self.text, "        if ({active}) {chain} <= 2'b11;").unwrap();
        writeln!(self.text, "        else {chain} <= {{{chain}[0], 1'b0}};").unwrap();
        self.text.push_str("    end\n");
        self.text.push_str("    wire ");
        self.name(&reset, || Site::Generated(domain.at, 1, "reset"));
        writeln!(self.text, " = {chain}[1];").unwrap();
        reset
    }

    fn domain(&mut self, d: &Design, name: &str, domain: &Domain, signals: &[&Signal]) {
        let clk = ident(&domain.clock);
        let mut events = match domain.edge {
            Edge::Rising => format!("posedge {clk}"),
            Edge::Falling => format!("negedge {clk}"),
            Edge::Both => format!("posedge {clk} or negedge {clk}"),
        };
        let reset = domain.reset.as_deref().map(|signal| {
            let signal = ident(signal);
            if domain.mode == ResetMode::AsyncSync {
                let reset = self.release(name, domain, &events, &signal);
                write!(events, " or posedge {reset}").unwrap();
                return reset;
            }
            if domain.mode == ResetMode::Async {
                write!(events, " or {}", assertion(&signal, domain.active_high)).unwrap();
            }
            condition(&signal, domain.active_high)
        });
        write!(self.text, "    always @({events}) begin").unwrap();
        self.end_line(domain.at);
        if let Some(active) = &reset {
            writeln!(self.text, "        if ({active}) begin").unwrap();
            for s in signals {
                match s.role {
                    Role::Reg {
                        reset: Some(id), ..
                    } => self.update(d, s, id, "            "),
                    Role::SyncLevel { .. } => {
                        write!(self.text, "            {} <= 1'd0;", meta(s)).unwrap();
                        self.end_line(s.at);
                        write!(self.text, "            {} <= 1'd0;", ident(&s.name)).unwrap();
                        self.end_line(s.at);
                    }
                    _ => unreachable!("checked reset value"),
                }
            }
            self.text.push_str("        end else begin\n");
        }
        let indent = if reset.is_some() {
            "            "
        } else {
            "        "
        };
        for s in signals {
            match &s.role {
                Role::Reg { next, .. } => self.update(d, s, *next, indent),
                Role::SyncLevel { source, source_at } => {
                    let first = meta(s);
                    write!(self.text, "{indent}{first} <= {};", ident(source)).unwrap();
                    self.end_line(*source_at);
                    write!(self.text, "{indent}{} <= {first};", ident(&s.name)).unwrap();
                    self.end_line(s.at);
                }
                _ => unreachable!("checked register"),
            }
        }
        if reset.is_some() {
            self.text.push_str("        end\n");
        }
        self.text.push_str("    end\n");
    }
}
