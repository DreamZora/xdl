//! L0 inspection only. Decimal conversion through floating point would change
//! values such as 1/3 second. Rational strings are exact in every JSON reader.
use super::bind::ns;
use super::TimingIr;
use super::{ClockInput, Origin};
use crate::dump::{integer, location};
use crate::ir::{Role, Type};
use crate::{ir::Design, project::Build, Compilation};
use serde_json::{json, Map, Value};

pub(super) fn source(origin: &Origin) -> Value {
    let mut value = location(origin.at);
    value["kind"] = json!(origin.kind);
    value["file"] = json!(origin.file);
    value
}

impl Compilation {
    pub fn timing_json(&self) -> Value {
        report(&self.design, &self.timing)
    }
}

impl Build {
    pub fn timing_json(&self) -> Value {
        report(&self.root().design, &self.timing)
    }
}

fn report(d: &Design, timing: &TimingIr) -> Value {
    let parameters: Map<_, _> = d
        .parameters
        .iter()
        .map(|(k, v)| (k.clone(), integer(v)))
        .collect();
    let clocks: Vec<_> = timing
        .clocks
        .iter()
        .map(|(port, c)| {
            let w = &c.waveform;
            json!({
                "port":port, "direction":ClockInput::DIRECTION, "bit":ClockInput::BIT,
                "declared_at":location(c.declared_at),
                "period_ns":ns(w.period.seconds()).to_string(),
                "rise_ns":ns(&w.rise).to_string(), "fall_ns":ns(&w.fall).to_string(),
                "frequency_hz":w.period.frequency().hertz().to_string(),
                "default_waveform":c.default_waveform,
                "sources":c.sources.iter().map(source).collect::<Vec<_>>(),
            })
        })
        .collect();
    let requirements: Vec<_> = timing
        .requirements
        .iter()
        .map(|r| {
            json!({
                "port":r.port, "kind":"frequency_equal", "operand":r.operand,
                "expected_hz":r.expected.hertz().to_string(),
                "defined_at":r.defined_at.map(location), "source":source(&r.origin),
            })
        })
        .collect();
    let mut unclocked = Vec::new();
    let mut io = Vec::new();
    for s in &d.signals {
        if matches!(s.role, Role::Input | Role::Output { .. }) {
            if s.ty != Type::Clock {
                if !timing.io.contains_key(&s.name) {
                    io.push(&s.name);
                }
            } else if !timing.clocks.contains_key(&s.name) {
                unclocked.push(&s.name);
            }
        }
    }
    let mut result = json!({
        "format":"xdl-timing-v1", "level":"L0", "scenario":"default",
        "module":d.module, "instance":d.module, "source":d.source, "parameters":parameters,
        "clocks":clocks, "requirements":requirements,
        "io_budgets":timing.io.values().map(|b|b.json()).collect::<Vec<_>>(),
        "unconstrained_clocks":unclocked, "unconstrained_io":io,
        "clock_relations":"unverified", "exceptions":[], "sta":"not_run"
    });
    // Move the finished array. Passing a Vec<Value> through json! serializes
    // every entry into another Value while retaining the original tree.
    result["clock_bindings"] = Value::Array(timing.bindings.iter().map(|b| b.json()).collect());
    result
}
