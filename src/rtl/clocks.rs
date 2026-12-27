//! A separate nonblocking update block per domain keeps coincident edges
//! independent of declaration order, including the first stage of sync_level.
use super::{ident, Rtl, Site};
use crate::ir::{Design, Domain, Edge, Id, Latch, ResetMode, Role, Signal, Type};
use crate::project::Build;
use std::borrow::Cow;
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

pub(super) fn local_reset(name: &str) -> String {
    format!("xdl${name}$reset")
}

// A common reset input may serve several domains. Forward a distinct
// synchronous-release signal per domain, never resynchronize it in a child.
// This physical interface is private to project output. Top-level ports and
// the logical design used for elaboration and simulation stay unchanged.
impl Build {
    pub(crate) fn output_design(&self, symbol: &str) -> Cow<'_, Design> {
        let definition = &self.definitions[symbol];
        let original = &definition.design;
        let top = symbol == self.top;
        if (top && original.instances.is_empty()) || definition.release_domains.is_empty() {
            return Cow::Borrowed(original);
        }
        let mut output = original.clone();
        if !top {
            for (key, domain) in &mut output.domains {
                if definition.release_domains.contains(key) {
                    let pin = local_reset(key);
                    output.signals.push(Signal {
                        name: pin.clone(),
                        at: domain.at,
                        ty: Type::Reset,
                        domain: Some(key.clone()),
                        role: Role::Input,
                    });
                    domain.reset = Some(pin);
                    domain.active_high = true;
                    domain.mode = ResetMode::Async;
                }
            }
        }
        for call in &mut output.instances {
            for (child, parent) in &call.domains {
                if self.definitions[&call.definition]
                    .release_domains
                    .contains(child)
                {
                    call.controls
                        .insert(local_reset(child), local_reset(parent));
                }
            }
        }
        Cow::Owned(output)
    }
}

fn edges(domain: &Domain) -> String {
    let clk = ident(&domain.clock);
    match domain.edge {
        Edge::Rising => format!("posedge {clk}"),
        Edge::Falling => format!("negedge {clk}"),
        Edge::Both => format!("posedge {clk} or negedge {clk}"),
    }
}

impl Rtl {
    // Emit release wires before their first use, even for wrapper domains
    // whose only sequential users live inside child instances.
    pub(super) fn releases(&mut self, d: &Design) {
        for name in super::rendered_releases(d) {
            let domain = &d.domains[&name];
            let signal = ident(domain.reset.as_deref().expect("async_sync reset"));
            self.release(&name, domain, &edges(domain), &signal);
        }
        for s in &d.signals {
            if matches!(s.role, Role::Released) {
                let reset = local_reset(s.domain.as_deref().expect("release domain"));
                self.text.push_str("    wire ");
                self.declaration(s);
                write!(self.text, " = !{reset};").unwrap();
                self.end_line(s.at);
            }
        }
    }

    pub(super) fn declare_level(&mut self, s: &Signal) {
        write!(self.text, "    {ASYNC_REG} ").unwrap();
        self.width(s.ty.width());
        self.name(&meta(s), || {
            Site::Generated(s.at, s.ty.width(), "sync_meta")
        });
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
    fn release(&mut self, name: &str, domain: &Domain, clock: &str, signal: &str) {
        let chain = format!("xdl${name}$release");
        let reset = local_reset(name);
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
    }

    fn domain(&mut self, d: &Design, name: &str, domain: &Domain, signals: &[&Signal]) {
        let mut events = edges(domain);
        let reset = domain.reset.as_deref().map(|signal| {
            let signal = ident(signal);
            if domain.mode == ResetMode::AsyncSync {
                let reset = local_reset(name);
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
                        write!(self.text, "            {} <= {}'d0;", meta(s), s.ty.width())
                            .unwrap();
                        self.end_line(s.at);
                        write!(
                            self.text,
                            "            {} <= {}'d0;",
                            ident(&s.name),
                            s.ty.width()
                        )
                        .unwrap();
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
