//! Keep value parameters symbolic for a checked subset of fixed module topologies.
//! A specialized graph has already discarded dead branches and loop bounds.
//! Use the very same input snapshot, never reverse-engineer formulas from it.
mod family;
mod hardware;
mod hierarchy;
mod natural;
mod observers;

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
    // Static name -> kind and expression in the emitting SV module.
    constants: BTreeMap<String, (ConstType, String)>,
    locals: BTreeMap<String, String>,
    signals: BTreeMap<String, Kind>,
    // If a static branch can change dependency edges, the default build's
    // feedback proof no longer covers all receiver configurations.
    pending: BTreeSet<String>,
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
        let name = format!("xumi${role}{}", self.locals.len());
        self.header
            .push((at, format!("localparam {name} = {expr}")));
        self.locals.insert(expr, name.clone());
        name
    }

    fn module(&mut self, m: &Module, build: &Build, symbol: &str) -> Result<()> {
        if let Some(t) = m.type_parameters().next() {
            return Err(unsupported(
                t.at,
                "type parameters require Xumi layout checking",
            ));
        }
        if let Some(f) = m.const_functions.first() {
            return Err(unsupported(
                f.name.at,
                "constant functions require Xumi evaluation",
            ));
        }
        #[cfg(feature = "pure-functions")]
        if let Some(f) = m.functions.first() {
            return Err(unsupported(
                f.name.at,
                "hardware functions require specialization",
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
        let instances = self.instances(build, symbol, block)?;
        for binding in &block.bindings {
            if let Binding::Instance(call) = binding {
                self.connect_instance(call, &instances[&call.name.text])?;
                self.pending.remove(&call.name.text);
            } else {
                self.binding(binding)?;
            }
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

    fn emit_module(
        &self,
        name: &str,
        m: &Module,
        source: &str,
        design_names: &BTreeSet<&str>,
    ) -> (String, Vec<Value>, Vec<Value>) {
        let mut text = String::new();
        let mut lines = Vec::new();
        let mut push = |at: Span, line: &str| {
            let path = if lines.is_empty() {
                format!("{source}:")
            } else {
                String::new()
            };
            writeln!(text, "{line}  // xumi:{path}{}:{}", at.line, at.column).unwrap();
            lines.push(json!({"sv_line":lines.len()+1,"at":at}));
        };
        let mut list = |at, start: String, entries: &Lines| {
            push(at, &start);
            for (i, (at, line)) in entries.iter().enumerate() {
                let comma = if i + 1 == entries.len() { "" } else { "," };
                push(*at, &format!("    {line}{comma}"));
            }
        };
        let module = format!("module {}", ident(name));
        if self.header.is_empty() {
            list(m.name.at, format!("{module} ("), &self.ports);
        } else {
            list(m.name.at, format!("{module} #("), &self.header);
            list(m.name.at, ") (".into(), &self.ports);
        }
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
            let mut error = format!("XUMI_INVALID_{reason}_L{}_C{}", at.line, at.column);
            if design_names.contains(error.as_str()) {
                // Source modules cannot end in a dollar sign.
                error.push('$');
            }
            push(
                *at,
                &format!("  if (({condition}) !== 1'b1) {error} xumi$guard{i}();"),
            );
            requirements.push(json!({"check":condition,"diagnostic":error,"at":at}));
        }
        for (at, line) in &self.body {
            push(*at, line);
        }
        push(m.end, "endmodule");
        (text, lines, requirements)
    }
}

fn contract(m: &Module, source: &str, requirements: Vec<Value>) -> Value {
    let parameters = m.params.iter().zip(&m.param_kinds).map(|((name,e),kind)| {
        json!({"name":name.text,"kind":kind,"expression":e.to_string(),"at":name.at})
    }).collect::<Vec<_>>();
    let derived = m
        .derived
        .iter()
        .chain(&m.constants)
        .map(|(name, expr)| json!({"name":name.text, "expression":expr.to_string(), "at":name.at}))
        .collect::<Vec<_>>();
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
    json!({
        "source":source,
        "parameters":parameters,"derived":derived,"requirements":requirements,
        "limits":{"port_or_register_bits":i32::MAX,"packed_array_bits":1 << 20,"collected_lanes":65536},
        "where":m.constraints.iter().map(|e| json!({"expression":e.to_string(),"at":e.at})).collect::<Vec<_>>(),
        "verified": verified,
    })
}

fn design_names(build: &Build) -> BTreeSet<&str> {
    build
        .definitions
        .values()
        .map(|unit| unit.design.module.as_str())
        .collect()
}

/// Emit one definition per reachable module. A receiver may instantiate it
/// at many parameter values, including ones absent from the default build.
pub fn emit(build: &Build) -> Result<(String, Value, Value)> {
    let root = build.source_module(&build.top);
    if root.params.is_empty() {
        return Err(unsupported(root.name.at, "no public value parameters"));
    }
    let hierarchical = !build.root().design.instances.is_empty();
    let mut text = String::new();
    let mut lines = Vec::new();
    let mut modules = serde_json::Map::new();
    let mut order = Vec::new();
    let names = design_names(build);
    let mut variable_edges = BTreeSet::new();
    for symbol in &build.order {
        let module = build.source_module(symbol);
        let name = &module.name.text;
        if modules.contains_key(name) {
            continue;
        }
        let design = &build.definitions[symbol].design;
        let source = source_path(&design.source);
        let mut emitter = Emitter::default();
        // Without generated bindings the existing pin-level cycle analysis
        // still applies. Otherwise require source-order wiring in this cone,
        // including references in branches inactive in the default build.
        let changed = module
            .blocks
            .iter()
            .flat_map(|b| &b.bindings)
            .any(|b| matches!(b, Binding::Generate(_)))
            || design
                .instances
                .iter()
                .any(|i| variable_edges.contains(&build.definitions[&i.definition].design.module));
        if changed {
            variable_edges.insert(name.clone());
            emitter
                .pending
                .extend(design.instances.iter().map(|i| i.name.clone()));
        }
        emitter.module(module, build, symbol).map_err(|mut error| {
            error.source.get_or_insert_with(|| design.source.clone());
            error
        })?;
        let (rtl, mut sites, checks) = emitter.emit_module(name, module, &source, &names);
        text.push_str(&rtl);
        let mut info = contract(module, &source, checks);
        if hierarchical {
            for (index, site) in sites.iter_mut().enumerate() {
                site["sv_line"] = json!(lines.len() + index + 1);
                site["source"] = json!(source);
                site["module"] = json!(name);
            }
            hierarchy::describe(&mut info, build, symbol, module);
        }
        lines.extend(sites);
        modules.insert(name.clone(), info);
        order.push(name);
    }
    let mut meta = if hierarchical {
        modules[&build.top].clone()
    } else {
        modules.remove(&build.top).unwrap()
    };
    let values = build.root().design.parameter_values();
    for p in meta["parameters"].as_array_mut().unwrap() {
        let name = p["name"].as_str().unwrap();
        let value = &values[name];
        p["default"] = json!(value);
    }
    meta["format"] = json!("xumi-parameters-v1");
    meta["top"] = json!(build.top);
    meta["overrides"] = json!("Supply integral SV constant expressions; avoid narrowing or overflowing the expression before passing it.");
    meta["reexport"] = json!([
        "Changed Xumi definitions, port or clock contracts",
        "Specialized monitors, timing and physical bindings"
    ]);
    let mut map =
        json!({"format":"xumi-parametric-map-v1","top":build.top,"source":meta["source"]});
    map["lines"] = Value::Array(lines);
    if hierarchical {
        map["format"] = json!("xumi-parametric-map-v2");
        meta["format"] = json!("xumi-parameters-v2");
        meta["definitions"] = json!(order);
        meta["modules"] = Value::Object(modules);
    }
    Ok((text, meta, map))
}

/// A symbolic design and its optional passive checkers are bound to the
/// same elaboration. Only the design belongs in the synthesis file list.
pub struct Package {
    pub rtl: String,
    pub contract: Value,
    pub map: Value,
    pub verification: Value,
    pub observers: String,
}

pub fn package(build: &Build, required: &BTreeSet<String>) -> Result<Package> {
    let (rtl, contract, map) = emit(build)?;
    let module = build.source_module(&build.top);
    if !required.is_empty() && module.verification.is_empty() {
        return Err(unsupported(
            module.name.at,
            format!("no top-level verification rules for {required:?}"),
        ));
    }
    let (verification, observers) = observers::render(build, module, required)?;
    Ok(Package {
        rtl,
        contract,
        map,
        verification,
        observers,
    })
}
