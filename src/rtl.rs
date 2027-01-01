//! Direct RTL output for one checked hardware definition, including its child instances.
mod cells;
pub use cells::{CellInstance, CellRtl, InstanceRtl};
mod clocks;
mod mapping;
pub use mapping::{GeneratedNetmap, MappedRtl};
mod memory;
mod names;
#[cfg(all(feature = "named-data", feature = "static-generate"))]
pub mod parametric;
mod verilog;

use crate::ir::{Bin, Design, Edge, Id, Instance, Op, ReadMode, ResetMode, Role, Signal};
use crate::{Error, Result, Span};
use mapping::Site;
use names::ident;
pub(crate) use names::source_path;
use std::collections::BTreeSet;
use std::fmt::Write;

// Run bottom-up once when building a definition. While emitting, the
// generated controls carry the same dependency across instance boundaries.
pub(crate) fn release_domains(
    d: &Design,
    child_needs: impl Fn(&Instance, &str) -> bool,
) -> BTreeSet<String> {
    if !d
        .domains
        .values()
        .any(|domain| domain.mode == ResetMode::AsyncSync)
    {
        return BTreeSet::new();
    }
    let mut used = BTreeSet::new();
    for signal in &d.signals {
        if matches!(
            signal.role,
            Role::Reg { .. } | Role::SyncLevel { .. } | Role::Released
        ) {
            used.insert(signal.domain.as_deref().expect("state domain"));
        }
    }
    for memory in &d.memories {
        if memory.clocked() {
            used.insert(memory.domain.as_str());
        }
    }
    for call in &d.instances {
        for (local, parent) in &call.domains {
            if child_needs(call, local) {
                used.insert(parent.as_str());
            }
        }
    }
    used.into_iter()
        .filter(|key| d.domains[*key].mode == ResetMode::AsyncSync)
        .map(str::to_owned)
        .collect()
}

pub(crate) fn rendered_releases(d: &Design) -> BTreeSet<String> {
    let mut domains = release_domains(d, |call, local| {
        call.controls.contains_key(&clocks::local_reset(local))
    });
    // Nested definitions receive a private pin from their parent in place
    // of another release chain. Their public reset still inhibits RAM writes.
    if !domains.is_empty() {
        for signal in &d.signals {
            if let Some(key) = &signal.domain {
                if signal.ty == crate::ir::Type::Reset && signal.name == clocks::local_reset(key) {
                    domains.remove(key);
                }
            }
        }
    }
    domains
}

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
    let path = comments.then(|| source_path(&d.source));
    emit_definition(d, &d.module, target, path.as_deref(), simulation)
}

/// The top retains its Xumi name. Each child is emitted once per specialization.
pub(crate) fn emit_definition(
    d: &Design,
    symbol: &str,
    target: &str,
    path: Option<&str>,
    simulation: bool,
) -> Result<String> {
    Ok(render(d, symbol, target, path, simulation, false)?.text)
}

/// Only the final text and module-relative marks can survive across edits.
/// In particular, never retain the Verilog emitter's temporary alias array.
#[derive(Debug)]
pub(crate) struct Chunk {
    pub(crate) text: String,
    sites: Option<Vec<(usize, usize, Site)>>,
}

impl Chunk {
    pub(crate) fn traced(&self) -> bool {
        self.sites.is_some()
    }

    pub(crate) fn trim_sites(&mut self) {
        if let Some(sites) = &mut self.sites {
            sites.shrink_to_fit();
        }
    }
}

pub(crate) fn render(
    d: &Design,
    symbol: &str,
    target: &str,
    path: Option<&str>,
    simulation: bool,
    trace: bool,
) -> Result<Chunk> {
    if matches!(target, "rtlil" | "gates") {
        if simulation {
            return Err(Error::new(
                d.at,
                "E_TARGET",
                "--sim-rtl does not apply to direct netlists",
            ));
        }
        let text = crate::rtlil::render(
            d,
            symbol,
            target,
            path,
            None,
            0,
            crate::rtlil::Rows::Json(None),
        )?;
        return Ok(Chunk { text, sites: None });
    }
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
    memory::check(d)?;
    #[cfg(test)]
    tests::rendered(target);
    let mut rtl = Rtl {
        text: String::new(),
        sites: trace.then(Vec::new),
        comments: path.is_some(),
        aliases: (target == "v").then(|| vec![None; d.nodes.len()]),
    };
    rtl.header(d, symbol, path);
    rtl.releases(d);
    if target == "v" {
        rtl.verilog_wires(d);
    } else {
        for s in &d.signals {
            if let Role::Let { bind } = s.role {
                rtl.text.push_str("    wire ");
                rtl.declaration(s);
                rtl.text.push_str(" = ");
                rtl.driver(d, s, bind);
                rtl.text.push(';');
                rtl.end_line(s.at);
            }
        }
    }
    rtl.instances(d);
    for m in &d.memories {
        rtl.memory(d, m);
    }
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
    Ok(Chunk {
        text: rtl.text,
        sites: rtl.sites,
    })
}

struct Rtl {
    text: String,
    sites: Option<Vec<(usize, usize, Site)>>,
    comments: bool,
    aliases: Option<Vec<Option<String>>>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ExprSite {
    Normal,
    SelfSized,
    InputPin,
}

impl Rtl {
    // Capture offsets at the write site. Ordinary RTL requests never
    // allocate a map or clone names for the location index.
    fn mark(&mut self, start: usize, site: impl FnOnce() -> Site) {
        if let Some(sites) = &mut self.sites {
            sites.push((start, self.text.len(), site()));
        }
    }

    fn name(&mut self, name: &str, site: impl FnOnce() -> Site) {
        let start = self.text.len();
        self.text.push_str(&ident(name));
        self.mark(start, site);
    }

    fn declaration(&mut self, s: &Signal) {
        self.width(s.ty.width());
        self.name(&s.name, || Site::Signal(s.name.clone()));
    }

    fn width(&mut self, width: usize) {
        if width > 1 {
            write!(self.text, "[{}:0] ", width - 1).unwrap();
        }
    }

    fn end_line(&mut self, at: Span) {
        if self.comments {
            write!(self.text, "  // xumi:{}:{}", at.line, at.column).unwrap();
        }
        self.text.push('\n');
    }

    fn ports(&mut self, d: &Design, symbol: &str, path: Option<&str>) {
        self.text.push_str("module ");
        self.name(symbol, || Site::Module);
        self.text.push('(');
        if let Some(path) = path.filter(|p| !p.is_empty()) {
            writeln!(
                self.text,
                "  // xumi:{}:{}:{}",
                path, d.at.line, d.at.column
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
            write!(self.text, "    {direction} ").unwrap();
            self.declaration(s);
            if ports.peek().is_some() {
                self.text.push(',');
            }
            self.end_line(s.at);
        }
        self.text.push_str(");\n");
    }

    fn header(&mut self, d: &Design, symbol: &str, path: Option<&str>) {
        self.ports(d, symbol, path);
        for m in &d.memories {
            self.declare_memory(m);
        }
        for s in &d.signals {
            // Declare port results before lets and width-fixing wires use them.
            let kind = match s.role {
                Role::Memory { index }
                    if d.memories[index].read.mode == ReadMode::Now
                        || memory::registered_bypass(&d.memories[index]) =>
                {
                    "wire"
                }
                Role::Reg { .. } | Role::Memory { .. } => "reg",
                Role::InstanceOutput => "wire",
                Role::SyncLevel { .. } => {
                    self.declare_level(s);
                    continue;
                }
                _ => continue,
            };
            write!(self.text, "    {kind} ").unwrap();
            self.declaration(s);
            self.text.push(';');
            self.end_line(s.at);
        }
    }

    fn instances(&mut self, d: &Design) {
        for instance in &d.instances {
            write!(self.text, "    {} ", ident(&instance.definition)).unwrap();
            self.name(&instance.name, || Site::Instance(instance.name.clone()));
            self.text.push('(');
            let mut sep = "";
            for (port, control) in &instance.controls {
                self.pin(sep, &instance.name, port);
                write!(self.text, "{})", ident(control)).unwrap();
                sep = ", ";
            }
            for (port, &id) in &instance.inputs {
                self.pin(sep, &instance.name, port);
                self.expression_at(d, id, ExprSite::InputPin);
                self.text.push(')');
                sep = ", ";
            }
            for (port, wire) in &instance.outputs {
                self.pin(sep, &instance.name, port);
                write!(self.text, "{})", ident(wire)).unwrap();
                sep = ", ";
            }
            self.text.push_str(");");
            self.end_line(instance.at);
        }
    }

    fn pin(&mut self, sep: &str, instance: &str, port: &str) {
        write!(self.text, "{sep}.").unwrap();
        self.name(port, || Site::Pin(instance.to_owned(), port.to_owned()));
        self.text.push('(');
    }

    fn assign(&mut self, d: &Design, s: &Signal, value: Id) {
        write!(self.text, "    assign {} = ", ident(&s.name)).unwrap();
        self.expression_line(d, s, value);
    }

    fn driver(&mut self, d: &Design, s: &Signal, value: Id) {
        let start = self.text.len();
        self.expression(d, value);
        self.mark(start, || {
            let kind = match s.role {
                Role::Reg { reset: Some(r), .. } if r == value => "reset",
                Role::Reg { .. } => "next",
                Role::Let { .. } => "bind",
                Role::Output { .. } if d.latch.is_some() => "follow",
                _ => "drive",
            };
            Site::Driver(s.name.clone(), value, kind)
        });
    }

    fn expression_line(&mut self, d: &Design, s: &Signal, value: Id) {
        self.driver(d, s, value);
        self.text.push(';');
        self.end_line(d.nodes[value].at);
    }

    fn expression(&mut self, d: &Design, id: Id) {
        self.expression_at(d, id, ExprSite::Normal);
    }

    fn expression_at(&mut self, d: &Design, id: Id, site: ExprSite) {
        let node = &d.nodes[id];
        let width = node.ty.width();
        let sv = self.aliases.is_none();
        // Preserve Xumi's result width before any surrounding operation can
        // change the evaluation width, e.g. wrapping add inside widening add.
        if let Some(aliases) = &self.aliases {
            if let Some(name) = &aliases[id] {
                self.text.push_str(name);
                return;
            }
        }
        if let Op::Binary(op @ (Bin::UMul | Bin::SMul), a, b) = node.op {
            // An equal-width unsigned pin already interprets the full product
            // as bits. Keep the size cast outermost there: Yosys 0.52 can
            // lose its width or reject the signed wire under $unsigned.
            // Inside expressions the product still has to be unsigned.
            let clear_sign = sv && site != ExprSite::InputPin;
            if clear_sign {
                self.text.push_str("$unsigned(");
            }
            if sv {
                write!(self.text, "{width}'(").unwrap();
            }
            self.text.push('(');
            for (i, id) in [a, b].into_iter().enumerate() {
                let cast = if op == Bin::SMul {
                    "$signed("
                } else {
                    "$unsigned("
                };
                self.text.push_str(cast);
                // Protect self-determined widths just like concatenation.
                self.expression_at(d, id, ExprSite::SelfSized);
                self.text.push(')');
                if i == 0 {
                    self.text.push_str(" * ");
                }
            }
            self.text.push(')');
            if sv {
                self.text.push(')');
            }
            if clear_sign {
                self.text.push(')');
            }
            return;
        }
        // Yosys 0.52 can use a pre-slice width for a compound SV operand
        // or instance actual. Fix the boundary to the checked IR width.
        let size_operand = site != ExprSite::Normal
            && matches!(
                node.op,
                Op::Binary(Bin::And | Bin::Or | Bin::Xor, ..) | Op::Mux(..)
            );
        if sv && (verilog::sized_op(node).is_some() || size_operand) {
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
                let operand = if cat {
                    ExprSite::SelfSized
                } else {
                    ExprSite::Normal
                };
                let size_concat = sv && cat && site == ExprSite::InputPin;
                if size_concat {
                    write!(self.text, "{width}'(").unwrap();
                }
                self.text.push(if cat { '{' } else { '(' });
                self.expression_at(d, *l, operand);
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
                    Bin::UMul | Bin::SMul => unreachable!(),
                });
                self.expression_at(d, *r, operand);
                self.text.push(if cat { '}' } else { ')' });
                if size_concat {
                    self.text.push(')');
                }
            }
        }
    }
}

#[cfg(test)]
pub(crate) mod tests;
