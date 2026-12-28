//! Structural RTLIL. Both targets share declarations, hierarchy and clocks.
//! No external tools or Verilog intermediate are needed.
mod bits;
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

struct Writer<'a> {
    text: String,
    path: Option<String>,
    gates: bool,
    serial: usize,
    line: usize,
    trace: Option<&'a mut Value>,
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
            trace_table(def, target, "wires").insert(
                sig.text.trim_start_matches('\\').to_owned(),
                json!({"source":at,"line":self.line,"msb":sig.width-1,"lsb":0}),
            );
        }
    }

    fn connect(&mut self, lhs: &Sig, rhs: &str) {
        self.line(format_args!("  connect {} {rhs}", lhs.text));
    }

    fn cell(&mut self, at: Span, kind: &str, params: &[(&str, String)], pins: &[(&str, &str)]) {
        self.source(at);
        let serial = self.serial;
        self.serial += 1;
        self.line(format_args!("  cell {kind} $xdl$c{serial}"));
        let target = self.target();
        if let Some(def) = self.trace.as_deref_mut() {
            trace_table(def, target, "cells").insert(
                format!("$xdl$c{serial}"),
                json!({"type":kind,"line":self.line,"source":at,"output":pins.last().unwrap().1}),
            );
        }
        for (key, value) in params {
            self.line(format_args!("    parameter \\{key} {value}"));
        }
        for (pin, value) in pins {
            self.line(format_args!("    connect \\{pin} {value}"));
        }
        self.line(format_args!("  end"));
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

// module() has already created both tables. Borrow the lookup keys so
// recording each cell or wire only allocates its own name.
fn trace_table<'a>(
    def: &'a mut Value,
    target: &str,
    table: &str,
) -> &'a mut serde_json::Map<String, Value> {
    def.get_mut("netlists")
        .and_then(|nets| nets.get_mut(target))
        .and_then(|net| net.get_mut(table))
        .and_then(Value::as_object_mut)
        .expect("initialized netlist trace")
}

fn site(name: &str, line: usize) -> Value {
    json!({"name":name,"line":line})
}

// Preflight before allocation. RTLIL stores widths and offsets as signed ints.
fn check(d: &Design, gates: bool) -> Result<()> {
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
) -> Result<String> {
    let gates = target == "gates";
    check(d, gates)?;
    let mut writer = Writer {
        text: String::new(),
        serial: 0,
        line: offset,
        gates,
        trace,
        path: path.map(|s| s.replace('\\', "\\\\").replace('"', "\\\"")),
    };
    writer.module(d, symbol);
    Ok(writer.text)
}
