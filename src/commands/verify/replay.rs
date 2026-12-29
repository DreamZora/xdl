//! Recheck a saved equivalence counterexample after an edit without a solver.
//! Only the sampled reference outputs are predictions; an external Monitor's
//! verdict depends on the original actual outputs and must not be reused.
use super::formal::{values, Interface};
use super::trials::{pins, Fields};
use serde::Deserialize;
use serde_json::{json, Value};
use xdl::project::Build;

#[derive(Deserialize)]
struct Report {
    format: String,
    module: String,
    reset: Option<String>,
    first: usize,
    last: usize,
    checks: Checks,
}

#[derive(Deserialize)]
struct Checks {
    equivalence: Witness,
}

#[derive(Deserialize)]
struct Witness {
    status: String,
    step: usize,
    inputs: Vec<Fields>,
    replay: Trace,
}
#[derive(Deserialize)]
struct Trace {
    phase: String,
    samples: Vec<Sample>,
}

#[derive(Deserialize)]
struct Sample {
    step: usize,
    actual: Fields,
    expected: Fields,
}

pub(super) fn run(build: &Build, path: &str) -> Result<Value, String> {
    let report: Report = serde_json::from_str(&crate::read_source(path)?)
        .map_err(|e| format!("E_VERIFY: {path}: expected an equivalence counterexample: {e}"))?;
    let top = Interface::new(build)?;
    let (first, phase) = if top.clock.is_some() {
        (2, "before")
    } else {
        (1, "after")
    };
    let witness = report.checks.equivalence;
    if report.format != "xdl-verify-v1"
        || report.module != top.name
        || report.reset != top.reset
        || report.first != first
        || witness.status != "counterexample"
        || witness.replay.phase != phase
        || !(first..=report.last).contains(&witness.step)
        || (top.clock.is_none() && report.last != 1)
        || witness.inputs.len() != witness.step
        || witness.replay.samples.len() != witness.step + 1 - first
    {
        return Err("E_VERIFY: incompatible or incomplete equivalence counterexample".into());
    }
    let mut sim = build
        .simulation_plan()
        .and_then(|plan| plan.interpreter())
        .map_err(|e| format!("{}: {}", e.code, e.message))?;
    let mut samples = witness.replay.samples.into_iter();
    let mut difference = None;
    let mut reproduced = true;
    for (i, fields) in witness.inputs.into_iter().enumerate() {
        let step = i + 1;
        let inputs = pins(fields).map_err(|e| format!("E_VERIFY: step {step}: {e}"))?;
        let error = |e: xdl::Error| format!("{}: step {step}: {}", e.code, e.message);
        let row = sim.step(&inputs).map_err(error)?;
        let actual = if top.clock.is_some() {
            let Some(before) = row.before else {
                continue;
            };
            before
        } else {
            row.after
        };
        let saved = samples.next().ok_or("E_VERIFY: missing observation")?;
        let parse = |fields| {
            let data = pins(fields).map_err(|e| format!("E_VERIFY: step {step}: {e}"))?;
            sim.validate(&data, true).map_err(error)?;
            Ok::<_, String>(data)
        };
        let expected = parse(saved.expected)?;
        let original = parse(saved.actual)?;
        if saved.step != step || (original != expected) != (step == witness.step) {
            return Err(format!(
                "E_VERIFY: inconsistent saved difference at step {step}"
            ));
        }
        reproduced &= actual == original;
        if difference.is_none() && actual != expected {
            difference = Some(
                json!({"step":step,"phase":phase,"inputs":values(&inputs),"expected":values(&expected),"actual":values(&actual)}),
            );
        }
    }
    Ok(
        json!({"module":top.name,"engine":"interpreter","samples":witness.step,"reproduced":reproduced,
        "status":if difference.is_some(){"failed"}else{"sampled"},"first":difference}),
    )
}
