//! Keep value parameters symbolic for a checked subset of one source module.
//! A specialized graph has already discarded dead branches and loop bounds.
//! Use the very same input snapshot, never reverse-engineer formulas from it.
mod family;
mod hardware;
mod natural;

use super::{ident, source_path};
use crate::ir::ResetMode;
use crate::project::Build;
use crate::syntax::{self, Binding, ConstType, Expr, ExprKind, Generate, Module, Name, Type};
use crate::{Error, Result, Span};
use family::Family;
use hardware::{Array, Kind};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

fn unsupported(at: Span, detail: impl std::fmt::Display) -> Error {
    Error::new(
        at,
        "E_PARAMETRIC",
        format!("{detail}; re-export a fixed configuration instead"),
    )
}

type Lines = Vec<(Span, String)>;

struct Check {
    at: Span,
    reason: &'static str,
    condition: String,
}

#[derive(Default)]
struct Emitter {
    header: Lines,
    ports: Lines,
    body: Lines,
    checks: Vec<Check>,
    constants: BTreeMap<String, ConstType>,
    locals: BTreeMap<String, String>,
    signals: BTreeMap<String, Kind>,
    arrays: BTreeMap<String, Array>,
    families: BTreeMap<String, Family>,
    // A loop index may select an array lane, not size a module-level net.
    axis: Option<(String, String)>,
}

impl Emitter {
    fn require(&mut self, at: Span, reason: &'static str, condition: String) {
        self.checks.push(Check {
            at,
            reason,
            condition,
        });
    }

    // Share expressions instead of replicating a growing arithmetic tree in
    // port dimensions, range checks, and downstream constant expressions.
    fn local(&mut self, at: Span, expr: String) -> String {
        self.named_local(at, "value", expr)
    }

    fn named_local(&mut self, at: Span, role: &str, expr: String) -> String {
        if let Some(name) = self.locals.get(&expr) {
            return name.clone();
        }
        let name = format!("xdl${role}{}", self.locals.len());
        self.header
            .push((at, format!("localparam {name} = {expr}")));
        self.locals.insert(expr, name.clone());
        name
    }

    fn module(&mut self, m: &Module) -> Result<()> {
        if let Some(t) = m.type_parameters().next() {
            return Err(unsupported(
                t.at,
                "type parameters require XDL layout checking",
            ));
        }
        if let Some(f) = m.const_functions.first() {
            return Err(unsupported(
                f.name.at,
                "constant functions require XDL evaluation",
            ));
        }
        #[cfg(feature = "pure-functions")]
        if let Some(f) = m.functions.first() {
            return Err(unsupported(
                f.name.at,
                "hardware functions require specialization",
            ));
        }
        if let Some(v) = m.verification.first() {
            return Err(unsupported(
                v.edge.at,
                "verification monitors need the fixed pin layout",
            ));
        }
        if let Some(clause) = m.timing.first() {
            use syntax::Timing::*;
            let at = match clause {
                Io(io) => io.at,
                Clock { at, .. } | Require { at, .. } => *at,
            };
            return Err(unsupported(at, "timing constraints require rebinding"));
        }
        #[cfg(feature = "interfaces")]
        if !m.interface_pins.is_empty() {
            return Err(unsupported(
                m.name.at,
                "grouped ports require interface expansion",
            ));
        }
        if m.blocks.len() != 1 || m.domains.len() > 1 || m.latch.is_some() || !m.channels.is_empty()
        {
            return Err(unsupported(
                m.name.at,
                "expected one combinational or clocked block",
            ));
        }
        let block = &m.blocks[0];
        if let Some(memory) = block.memories.first() {
            return Err(unsupported(
                memory.name.at,
                "memory interfaces require specialization",
            ));
        }
        if let Some((name, _)) = block.levels.first() {
            return Err(unsupported(name.at, "synchronizers require clock analysis"));
        }
        self.parameters(m)?;
        for data in &m.data {
            let Some(array) = &data.array else {
                return Err(unsupported(
                    data.name.at,
                    "expected a one-dimensional array",
                ));
            };
            self.array(&data.name, array)?;
        }
        let mut outputs = BTreeMap::new();
        for port in &m.ports {
            let at = port.name.at;
            let dir = if port.input { "input" } else { "output" };
            let name = ident(&port.name.text);
            let range = match &port.ty {
                Type::Clock | Type::Reset => String::new(),
                ty => {
                    let kind = self.ty(ty)?;
                    let range = kind.range();
                    if port.input {
                        self.signals.insert(port.name.text.clone(), kind);
                    } else {
                        outputs.insert(port.name.text.as_str(), kind);
                    }
                    range
                }
            };
            self.ports.push((at, format!("{dir} wire {range}{name}")));
        }
        for reg in &block.regs {
            let kind = self.ty(&reg.ty)?;
            self.body.push((
                reg.name.at,
                format!("  reg {}{};", kind.range(), ident(&reg.name.text)),
            ));
            self.signals.insert(reg.name.text.clone(), kind);
        }
        for binding in &block.bindings {
            self.binding(binding)?;
        }
        if let Some(family) = self.families.values().next() {
            return Err(unsupported(
                family.at,
                "indexed lets must feed array_collect",
            ));
        }

        if let Some(domain) = m.domains.first() {
            let edge = match domain.edge.text.as_str() {
                "rising" => "posedge",
                "falling" => "negedge",
                _ => return Err(unsupported(domain.edge.at, "expected one clock edge")),
            };
            let reset = match &domain.reset {
                None => None,
                Some(r) if r.mode == ResetMode::Sync => Some(format!(
                    "{}{}",
                    if r.active_high { "" } else { "!" },
                    ident(&r.signal.text)
                )),
                Some(r) => return Err(unsupported(r.signal.at, "expected synchronous reset")),
            };
            if !block.regs.is_empty() {
                self.body.push((
                    domain.edge.at,
                    format!("  always @({edge} {}) begin", ident(&domain.clock.text)),
                ));
                for (name, expr) in &block.next {
                    let reg = block
                        .regs
                        .iter()
                        .find(|r| r.name.text == name.text)
                        .ok_or_else(|| {
                            unsupported(name.at, "expected scalar or packed register")
                        })?;
                    let kind = self.signals[&name.text].clone();
                    let next = self.operand(expr, &kind)?;
                    let rhs = match (&reset, &reg.init) {
                        (Some(test), Some(init)) => {
                            format!("{test} ? {} : {next}", self.operand(init, &kind)?)
                        }
                        (None, None) => next,
                        _ => {
                            return Err(unsupported(
                                name.at,
                                "expected matching initialization and reset",
                            ))
                        }
                    };
                    self.body
                        .push((name.at, format!("    {} <= {rhs};", ident(&name.text))));
                }
                self.body.push((block.end, "  end".into()));
            }
        }
        for (name, expr) in &block.drives {
            let kind = outputs
                .get(name.text.as_str())
                .ok_or_else(|| unsupported(name.at, "expected a direct output port"))?;
            let rhs = self.operand(expr, kind)?;
            self.body
                .push((name.at, format!("  assign {} = {rhs};", ident(&name.text))));
        }
        Ok(())
    }

    fn finish(self, build: &Build, m: &Module) -> (String, Value, Value) {
        let source = source_path(&build.root().design.source);
        let mut text = String::new();
        let mut lines = Vec::new();
        let mut push = |at: Span, line: &str| {
            let path = if lines.is_empty() {
                format!("{source}:")
            } else {
                String::new()
            };
            writeln!(text, "{line}  // xdl:{path}{}:{}", at.line, at.column).unwrap();
            lines.push(json!({"sv_line":lines.len()+1,"at":at}));
        };
        let mut list = |at, start: String, entries: &Lines| {
            push(at, &start);
            for (i, (at, line)) in entries.iter().enumerate() {
                let comma = if i + 1 == entries.len() { "" } else { "," };
                push(*at, &format!("    {line}{comma}"));
            }
        };
        list(
            m.name.at,
            format!("module {} #(", ident(&m.name.text)),
            &self.header,
        );
        list(m.name.at, ") (".into(), &self.ports);
        push(m.name.at, ");");
        let mut requirements = Vec::new();
        let mut guards = BTreeSet::new();
        for (i, check) in self.checks.iter().enumerate() {
            let Check {
                at,
                reason,
                condition,
            } = check;
            // A failed generate branch must block synthesis too, not merely
            // raise a time-zero simulation warning that a synthesizer drops.
            if !guards.insert((reason, condition)) {
                continue;
            }
            let error = format!("XDL_INVALID_{reason}_L{}_C{}", at.line, at.column);
            push(
                *at,
                &format!("  if (({condition}) !== 1'b1) {error} xdl$guard{i}();"),
            );
            requirements.push(json!({"check":condition,"diagnostic":error,"at":at}));
        }
        for (at, line) in self.body {
            push(at, &line);
        }
        push(m.end, "endmodule");
        let values = build.root().design.parameter_values();
        let parameters = m
            .params
            .iter()
            .zip(&m.param_kinds)
            .map(|((name, e), kind)| {
                json!({"name": name.text, "kind": kind, "default":values[&name.text],
                "expression":e.to_string(), "at":name.at})
            })
            .collect::<Vec<_>>();
        let derived = m.derived.iter().chain(&m.constants).map(|(name,expr)| {
            json!({"name":name.text, "expression":expr.to_string(), "at":name.at})
        }).collect::<Vec<_>>();
        let verified = m
            .verified
            .iter()
            .map(|group| {
                group
                    .iter()
                    .map(|c| json!({"expression":c.to_string(),"at":c.at}))
                    .collect::<Vec<_>>()
            })
            .collect::<Vec<_>>();
        let metadata = json!({
            "format":"xdl-parameters-v1","top":build.top,"source":source,
            "parameters":parameters,"derived":derived,"requirements":requirements,
            "limits":{"port_or_register_bits":i32::MAX,"packed_array_bits":1 << 20,"collected_lanes":65536},
            "where":m.constraints.iter().map(|e| json!({"expression":e.to_string(),"at":e.at})).collect::<Vec<_>>(),
            "verified": verified,
            "overrides":"Supply integral SV constant expressions; avoid narrowing or overflowing the expression before passing it.",
            "reexport":["Changed XDL definitions, port or clock contracts", "Specialized monitors, timing and physical bindings"]
        });
        let map =
            json!({"format":"xdl-parametric-map-v1","top":build.top,"source":source,"lines":lines});
        (text, metadata, map)
    }
}

/// Emit one symbolic module and its parameter contract from a checked default build.
pub fn emit(build: &Build) -> Result<(String, Value, Value)> {
    let root = &build.root().design;
    let (_, text) = build
        .source_files()
        .find(|(path, _)| *path == root.source)
        .ok_or_else(|| unsupported(root.at, "missing source snapshot"))?;
    let module = syntax::parse_standalone(text)?;
    if module.params.is_empty() {
        return Err(unsupported(module.name.at, "no public value parameters"));
    }
    let mut emitter = Emitter::default();
    emitter.module(&module)?;
    Ok(emitter.finish(build, &module))
}
