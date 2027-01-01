//! Structural RTLIL. Both targets share declarations, hierarchy and clocks.
//! No external tools or Verilog intermediate are needed.
pub(crate) mod bits;
mod logic;
mod memory;
mod state;

use crate::ir::{Design, Edge, Op, Role};
use crate::{Error, Result, Span};
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::fmt::Write;

struct Sig {
    text: String,
    width: usize,
}

fn name(raw: &str) -> String {
    format!("\\{}", raw.replace('.', "$"))
}

impl Sig {
    fn named(raw: &str, width: usize) -> Self {
        Self {
            text: name(raw),
            width,
        }
    }

    fn constant(value: &BigUint, width: usize) -> Self {
        Self {
            text: format!("{width}'{value:0width$b}"),
            width,
        }
    }

    // Non-constant operands are always wires. Never select a range from
    // a concatenation or apply a second part select to an existing range.
    fn select(&self, low: usize, width: usize) -> String {
        if width == self.width {
            return self.text.clone();
        }
        if let Some((_, bits)) = self.text.split_once('\'') {
            let end = self.width - low;
            return format!("{width}'{}", &bits[end - width..end]);
        }
        if width == 1 {
            format!("{} [{low}]", self.text)
        } else {
            format!("{} [{}:{low}]", self.text, low + width - 1)
        }
    }

    fn bit(&self, index: usize) -> String {
        self.select(index, 1)
    }
}

// The compact representation is for direct pretty-printed CLI output.
// Field declaration order must equal serde_json::Value's sorted key order.
#[derive(serde::Serialize)]
struct Source {
    column: usize,
    end_column: usize,
    line: usize,
}

impl From<Span> for Source {
    fn from(at: Span) -> Self {
        Self {
            column: at.column,
            end_column: at.end_column,
            line: at.line,
        }
    }
}

#[derive(serde::Serialize)]
struct Wire {
    line: usize,
    lsb: usize,
    msb: usize,
    source: Source,
}

#[derive(serde::Serialize)]
struct Cell {
    line: usize,
    output: String,
    source: Source,
    #[serde(rename = "type")]
    kind: String,
}

#[derive(Default, serde::Serialize)]
pub(crate) struct Tables {
    cells: std::collections::BTreeMap<String, Cell>,
    wires: std::collections::BTreeMap<String, Wire>,
}

pub(crate) enum Rows<'a> {
    Json(Option<Value>),
    Compact(&'a mut Tables),
}

struct Writer<'a> {
    text: String,
    path: Option<String>,
    gates: bool,
    serial: usize,
    line: usize,
    trace: Option<&'a mut Value>,
    rows: Rows<'a>,
    // A later row with the same key cannot undo a generator error.
    trace_error: Option<Error>,
}

impl Writer<'_> {
    fn target(&self) -> &'static str {
        if self.gates {
            "gates"
        } else {
            "rtlil"
        }
    }

    fn line(&mut self, args: std::fmt::Arguments<'_>) {
        writeln!(self.text, "{args}").unwrap();
        self.line += 1;
    }

    fn source(&mut self, at: Span) {
        if let Some(path) = &self.path {
            writeln!(
                self.text,
                "  attribute \\src \"{path}:{}.{}-{}.{}\"",
                at.line, at.column, at.line, at.end_column
            )
            .unwrap();
            self.line += 1;
        }
    }

    fn declare_wire(&mut self, sig: &Sig, at: Span, port: &str, sync: bool) {
        if sync {
            self.line(format_args!("  attribute \\ASYNC_REG \"TRUE\""));
        }
        self.source(at);
        self.line(format_args!(
            "  wire width {} {port}{}",
            sig.width, sig.text
        ));
    }

    // Signal declarations are tracked by module(). Only record wires
    // introduced by the backend here, independent of their spelling.
    fn internal_wire(&mut self, sig: &Sig, at: Span, sync: bool) {
        self.declare_wire(sig, at, "", sync);
        let target = self.target();
        if let Some(def) = self.trace.as_deref_mut() {
            let name = sig.text.trim_start_matches('\\').to_owned();
            let result = match &mut self.rows {
                Rows::Compact(tables) => {
                    tables.wires.insert(
                        name,
                        Wire {
                            line: self.line,
                            lsb: 0,
                            msb: sig.width - 1,
                            source: at.into(),
                        },
                    );
                    Ok(())
                }
                Rows::Json(old) => record(
                    def,
                    target,
                    old.as_ref(),
                    "wires",
                    name,
                    json!({"source":at,"line":self.line,"msb":sig.width-1,"lsb":0}),
                    at,
                ),
            };
            if let Err(err) = result {
                self.trace_error.get_or_insert(err);
            }
        }
    }

    fn connect(&mut self, lhs: &Sig, rhs: &str) {
        self.line(format_args!("  connect {} {rhs}", lhs.text));
    }

    fn cell(
        &mut self,
        at: Span,
        kind: &str,
        params: &[(&str, String)],
        pins: &[(&str, &str)],
    ) -> usize {
        self.source(at);
        let serial = self.serial;
        self.serial += 1;
        self.line(format_args!("  cell {kind} $xumi$c{serial}"));
        let line = self.line;
        let target = self.target();
        if let Some(def) = self.trace.as_deref_mut() {
            let name = format!("$xumi$c{serial}");
            let Some(&(_, output)) = pins.last() else {
                self.trace_error.get_or_insert_with(|| {
                    Error::new(
                        at,
                        "E_TARGET",
                        format!("missing output pin for {target} cell {name}"),
                    )
                });
                return line;
            };
            let result = match &mut self.rows {
                Rows::Compact(tables) => {
                    tables.cells.insert(
                        name,
                        Cell {
                            line,
                            output: output.to_owned(),
                            source: at.into(),
                            kind: kind.to_owned(),
                        },
                    );
                    Ok(())
                }
                Rows::Json(old) => record(
                    def,
                    target,
                    old.as_ref(),
                    "cells",
                    name,
                    json!({"type":kind,"line":line,"source":at,"output":output}),
                    at,
                ),
            };
            if let Err(err) = result {
                self.trace_error.get_or_insert(err);
            }
        }
        for (key, value) in params {
            self.line(format_args!("    parameter \\{key} {value}"));
        }
        for (pin, value) in pins {
            self.line(format_args!("    connect \\{pin} {value}"));
        }
        self.line(format_args!("  end"));
        line
    }

    fn instances(&mut self, design: &Design, nodes: &[Sig]) {
        for call in &design.instances {
            self.source(call.at);
            self.line(format_args!("  cell \\{} \\{}", call.definition, call.name));
            let target = self.target();
            if let Some(def) = self.trace.as_deref_mut() {
                def["instances"][&call.name][target] = site(&call.name, self.line);
            }
            let mut pin = |port: &str, value: &str| {
                self.line(format_args!("    connect \\{port} {value}"));
                if let Some(def) = self.trace.as_deref_mut() {
                    def["instances"][&call.name]["pins"][port][target] = site(port, self.line);
                }
            };
            for (port, source) in &call.controls {
                pin(port, &name(source));
            }
            for (port, id) in &call.inputs {
                pin(port, &nodes[*id].text);
            }
            for (port, wire) in &call.outputs {
                pin(port, &name(wire));
            }
            self.line(format_args!("  end"));
        }
    }

    fn module(&mut self, design: &Design, symbol: &str) {
        let target = self.target();
        self.source(design.at);
        self.line(format_args!("module \\{symbol}"));
        if let Some(def) = self.trace.as_deref_mut() {
            def[target] = site(symbol, self.line);
            def["netlists"][target] = json!({"cells":{}, "wires":{}});
        }
        let mut index = 0;
        for signal in &design.signals {
            let wire = Sig::named(&signal.name, signal.ty.width());
            let port = match signal.role {
                Role::Input | Role::Output { .. } => {
                    index += 1;
                    let dir = if matches!(signal.role, Role::Input) {
                        "input"
                    } else {
                        "output"
                    };
                    format!("{dir} {index} ")
                }
                _ => String::new(),
            };
            self.declare_wire(
                &wire,
                signal.at,
                &port,
                matches!(signal.role, Role::SyncLevel { .. }),
            );
            if let Some(def) = self.trace.as_deref_mut() {
                def["signals"][&signal.name][target] = site(&wire.text[1..], self.line);
            }
        }
        let mut nodes = Vec::with_capacity(design.nodes.len());
        for node in &design.nodes {
            nodes.push(self.node(node, &nodes));
        }
        self.drivers(design, &nodes);
        self.line(format_args!("end"));
    }
}

// When verifying, retain only the last comparison per generated key.
// This has the same overwrite semantics as inserting the complete rows.
fn record(
    def: &mut Value,
    target: &str,
    previous: Option<&Value>,
    table: &str,
    name: String,
    row: Value,
    at: Span,
) -> Result<()> {
    let incompatible = || {
        Error::new(
            at,
            "E_TARGET",
            format!("incompatible generated {target} {table} trace for {name}"),
        )
    };
    let value = match previous {
        None => row,
        Some(old) => {
            let packed = crate::verify_map::pack(row, table).ok_or_else(incompatible)?;
            Value::Bool(old[table].get(&name) == Some(&packed))
        }
    };
    def.get_mut("netlists")
        .and_then(|nets| nets.get_mut(target))
        .and_then(|net| net.get_mut(table))
        .and_then(Value::as_object_mut)
        .ok_or_else(incompatible)?
        .insert(name, value);
    Ok(())
}

// Equal keys and complete row values in both tables, no third member.
// Count distinct keys so renaming or adding a key cannot pass.
fn matches_trace(old: &Value, current: &Value) -> bool {
    old.as_object().is_some_and(|o| o.len() == 2)
        && current.as_object().is_some_and(|o| o.len() == 2)
        && ["cells", "wires"].into_iter().all(|field| {
            let Some(checks) = current[field].as_object() else {
                return false;
            };
            old[field]
                .as_object()
                .is_some_and(|rows| rows.len() == checks.len())
                && checks.values().all(|v| v.as_bool() == Some(true))
        })
}

fn site(name: &str, line: usize) -> Value {
    json!({"name":name,"line":line})
}

// Preflight before allocation. RTLIL stores widths and offsets as signed ints.
pub(crate) fn check(d: &Design, gates: bool) -> Result<()> {
    if let Some(domain) = d.domains.values().find(|d| d.edge == Edge::Both) {
        return Err(Error::new(
            domain.at,
            "E_TARGET",
            "dual-edge state has no synthesizable RTLIL mapping",
        ));
    }
    let mut budget = 1usize << 20;
    for m in &d.memories {
        let size = m
            .width
            .checked_mul(m.depth)
            .filter(|n| *n <= i32::MAX as usize)
            .ok_or_else(|| {
                Error::new(
                    m.at,
                    "E_TARGET",
                    "RTLIL memory bit count exceeds signed 32-bit range",
                )
            })?;
        // Even without an image the word-level array needs full-width mask
        // and guard constants. Gates allocate every word and a row decoder.
        let bits = if gates || m.initial.is_some() {
            size
        } else {
            m.width
        };
        let decoder = if gates && m.write.is_some() {
            d.nodes[m.read.address].ty.width().saturating_mul(m.depth)
        } else {
            0
        };
        budget = budget
            .checked_sub(bits.saturating_add(decoder))
            .ok_or_else(|| {
                Error::new(
                    m.at,
                    "E_TARGET",
                    "RTLIL memory expansion exceeds 1048576 bits per definition",
                )
            })?;
    }
    for (width, at, expand) in d.signals.iter().map(|s| (s.ty.width(), s.at, gates)).chain(
        d.nodes
            .iter()
            .map(|n| (n.ty.width(), n.at, gates || matches!(n.op, Op::Const(_)))),
    ) {
        if width > i32::MAX as usize {
            return Err(Error::new(
                at,
                "E_TARGET",
                "RTLIL width exceeds signed 32-bit range",
            ));
        }
        if expand {
            budget = budget.checked_sub(width).ok_or_else(|| {
                Error::new(
                    at,
                    "E_TARGET",
                    "RTLIL bit expansion exceeds 1048576 bits per definition",
                )
            })?;
        }
    }
    if gates {
        // Operand and result widths alone do not bound a multiplier.
        // Charge each partial product bit before allocating any gate lanes.
        for node in &d.nodes {
            if let Op::Binary(crate::ir::Bin::UMul | crate::ir::Bin::SMul, a, b) = node.op {
                let partials = d.nodes[a].ty.width().saturating_mul(d.nodes[b].ty.width());
                budget = budget.checked_sub(partials).ok_or_else(|| {
                    Error::new(
                        node.at,
                        "E_TARGET",
                        "RTLIL product expansion exceeds 1048576 bits per definition",
                    )
                })?;
            }
        }
    }
    Ok(())
}

pub(crate) fn render(
    d: &Design,
    symbol: &str,
    target: &str,
    path: Option<&str>,
    trace: Option<&mut Value>,
    offset: usize,
    rows: Rows<'_>,
) -> Result<String> {
    let gates = target == "gates";
    check(d, gates)?;
    #[cfg(test)]
    crate::rtl::tests::rendered(target);
    let mut writer = Writer {
        text: String::new(),
        serial: 0,
        line: offset,
        gates,
        trace,
        rows,
        trace_error: None,
        path: path.map(|s| s.replace('\\', "\\\\").replace('"', "\\\"")),
    };
    writer.module(d, symbol);
    if let Some(err) = writer.trace_error {
        return Err(err);
    }
    if let Rows::Json(Some(old)) = writer.rows {
        let current = writer
            .trace
            .and_then(|def| def.get_mut("netlists"))
            .and_then(|nets| nets.get_mut(target))
            .ok_or_else(|| Error::new(d.at, "E_TARGET", "missing generated netlist trace"))?;
        // compare_map still owns error ordering. Only a match may equal
        // the null left by Value::take, even for a malformed saved value.
        *current = if matches_trace(&old, current) {
            Value::Null
        } else {
            Value::Bool(false)
        };
    }
    Ok(writer.text)
}
