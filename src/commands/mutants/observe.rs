//! Keep verdicts from the original public inputs separate from any extra
//! witness generated with the reference. A new witness is *not* test coverage.
use super::plan::Models;
use crate::commands::{bench::Bench, verify::calendar};
use crate::{vectors, Files};
use serde_json::{json, Value};
use std::time::Duration;
use xdl::sim::SimulationPlan;

pub(super) enum Input {
    Vectors { text: String, events: bool },
    Bench(String),
    Calendar(Value),
}

impl Input {
    pub fn vectors(text: String, events: bool) -> Result<Self, String> {
        let mut checked = 0;
        for (i, line) in text.lines().enumerate() {
            if i >= 100_000 {
                return Err("too many rows".into());
            }
            let row = xdl::strict_json(line).map_err(|e| format!("row {}: {e}", i + 1))?;
            checked += usize::from(row.get("expect").is_some() || row.get("before").is_some());
        }
        if checked == 0 {
            return Err("expected at least one observation".into());
        }
        Ok(Self::Vectors { text, events })
    }
}

pub(super) struct Test {
    pub name: String,
    pub config: usize,
    pub probe: bool,
    pub input: Input,
    pub path: String,
}

impl Test {
    pub fn run(
        &self,
        files: &Files,
        original: &Models,
        candidate: &Models,
        timeout: Duration,
    ) -> Result<Value, String> {
        let reference = &original.builds[self.config];
        let design = &candidate.builds[self.config];
        let mut report = match &self.input {
            Input::Vectors { text, events } => {
                let sim = design.simulation_plan().map_err(|e| files.diagnostic(e))?;
                let mut record = match vectors::planned_to(sim, *events, text, std::io::sink()) {
                    Ok(()) => json!({"status":"passed","rows":text.lines().count()}),
                    Err(e) if e.code == "E_MISMATCH" => {
                        let first = e.context.and_then(|c| c.event).expect("structured replay");
                        let expected = reference
                            .simulation_plan()
                            .map_err(|e| files.diagnostic(e))?;
                        let reduced = shrink(expected, sim, *events, text, &first);
                        json!({"status":"failed","first":first,"reduced":reduced})
                    }
                    Err(e) if e.code == "E_UNINITIALIZED" => {
                        json!({"status":"unknown","diagnostic":files.diagnostic(e)})
                    }
                    Err(e) => return Err(files.diagnostic(e)),
                };
                record["mode"] = json!(if *events { "events" } else { "sim" });
                record
            }
            Input::Bench(text) => {
                let mut result =
                    Bench::bind(files, design, text, &self.path, false)?.execute(true)?;
                // Keep just the failing prefix and score, not one full copy of
                // a successful trace per mutant.
                if result["status"] != "failed" {
                    result.as_object_mut().unwrap().remove("trace");
                }
                result
            }
            Input::Calendar(raw) => {
                // A public assertion compares only the pins it declares. An
                // independent probe compares all pins to the trusted design.
                let (left, right) = if self.probe {
                    (reference, Some(design))
                } else {
                    (design, None)
                };
                calendar::check_input(left, right, raw.clone(), timeout)?
            }
        };
        report["params"] =
            crate::commands::verify::formal::values(&design.root().design.parameters);
        Ok(report)
    }
}

// Reduce a fixed trace without keeping stale expected values from removed
// cycles. Preserve the reset/initial observation, the offending input, the
// observation mask and the identity of the first difference on the new trace.
fn shrink(
    reference: &SimulationPlan,
    candidate: &SimulationPlan,
    events: bool,
    text: &str,
    first: &Value,
) -> Value {
    const LIMIT: usize = 128;
    let count = first["index"].as_u64().unwrap() as usize;
    let rows: Vec<Value> = text
        .lines()
        .take(count)
        .map(|line| serde_json::from_str(line).expect("validated vector"))
        .collect();
    let mut indices: Vec<_> = (1..=count).collect();
    let mut keep = rows.clone();
    let mut attempts = 0;
    let mut step = count.saturating_sub(2);
    let mut target = first.clone();
    while step > 0 && attempts < LIMIT {
        let mut i = 1;
        while i + step < indices.len() && attempts < LIMIT {
            attempts += 1;
            let mut proposed = indices.clone();
            proposed.drain(i..i + step);
            let mut retained: Vec<_> = proposed.iter().map(|&n| rows[n - 1].clone()).collect();
            let witness = try_reduction(reference, candidate, events, &mut retained);
            target["index"] = json!(proposed.len());
            if witness.as_ref() == Some(&target) {
                indices = proposed;
                keep = retained;
            } else {
                i += step;
            }
        }
        step /= 2;
    }
    target["index"] = json!(indices.len());
    json!({"indices":indices,"rows":keep,"first":target,"attempts":attempts,
        "budget_exhausted":attempts==LIMIT})
}

fn try_reduction(
    reference: &SimulationPlan,
    candidate: &SimulationPlan,
    events: bool,
    rows: &mut [Value],
) -> Option<Value> {
    let mut observed = Vec::new();
    vectors::planned_with_expectations(
        reference,
        events,
        &lines(rows),
        &mut observed,
        vectors::Expectations::Observe,
    )
    .ok()?;
    for (row, sample) in rows.iter_mut().zip(observed.split(|&byte| byte == b'\n')) {
        let outputs: Value = serde_json::from_slice(sample).ok()?;
        for (field, phase) in [("before", "before"), ("expect", "after")] {
            if let Some(expected) = row.get_mut(field) {
                *expected = outputs[phase].clone();
            }
        }
    }
    let error = vectors::planned_to(candidate, events, &lines(rows), std::io::sink()).err()?;
    if error.code == "E_MISMATCH" {
        error.context?.event
    } else {
        None
    }
}

fn lines(rows: &[Value]) -> String {
    use std::fmt::Write;
    let mut text = String::new();
    for row in rows {
        writeln!(text, "{row}").unwrap();
    }
    text
}
