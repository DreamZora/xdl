//! cargo run --locked --release --example profile_replay -- case.json vectors.jsonl
//! Use --features profile-replay in a separate build for diagnostic breakdowns.
//! A case has sources (top first), params and optional images. Each row needs a full
//! expect map, plus before for all clocked samples after the first reset.
#[path = "profile_replay/common.rs"]
mod common;

use common::{build_case, check, decode, encode, replay, Case};
use serde_json::{json, Value};
use std::{fs, time::Instant};
use xumi::{project::Build, sim::Interpreter};

#[cfg(feature = "profile-replay")]
#[path = "profile_replay/allocations.rs"]
mod allocations;

fn measure(case: Case, text: &str) -> Result<Value, String> {
    let (build, start, built) = build_case(case)?;
    let mut row = run(&build, text, false)?;
    row["build_ns"] = json!((built - start).as_nanos());
    Ok(row)
}

// Each run starts at reset and keeps all observations. The two modes differ
// only in whether the graph and compiled program can outlive the interpreter.
fn run(build: &Build, text: &str, shared: bool) -> Result<Value, String> {
    // Exclude destruction of the builder and source buffers from model time.
    let built = Instant::now();
    let owned;
    let (design, mut sim) = if shared {
        let plan = build.simulation_plan().map_err(|e| format!("{e:?}"))?;
        (
            plan.design(),
            plan.interpreter().map_err(|e| format!("{e:?}"))?,
        )
    } else {
        owned = build.simulation_design().map_err(|e| format!("{e:?}"))?;
        (
            &owned,
            Interpreter::new(&owned).map_err(|e| format!("{e:?}"))?,
        )
    };
    let names: Vec<_> = sim.outputs().map(|port| port.name.as_str()).collect();
    let clocked = !design.domains.is_empty();
    let ready = Instant::now();
    let rows = decode(text)?;
    let decoded = Instant::now();

    let begin = Instant::now();
    let samples = replay(&mut sim, &rows, clocked)?;
    let stop = Instant::now();
    check(&rows, &names, &samples)?;
    let checked = Instant::now();
    let encoded = encode("interpreter", &names, &samples);
    let end = Instant::now();
    let report = json!({
        "instrumented": cfg!(feature = "profile-replay"),
        "capture": "slots",
        "arithmetic": sim.arithmetic(),
        "slots": sim.slot_count(),
        "instructions": sim.instruction_count(),
        "samples": samples.has_before.len(),
        "nodes": design.nodes.len(),
        "model_ns": (ready-built).as_nanos(),
        "decode_ns": (decoded-ready).as_nanos(),
        "kernel_ns": (stop-begin).as_nanos(),
        "check_ns": (checked-stop).as_nanos(),
        "encode_ns": (end-checked).as_nanos(),
        "encoded_bytes": encoded.len(),
    });

    #[cfg(feature = "profile-replay")]
    let report = {
        let mut report = report;
        let profile = sim.profile();
        let residual = (stop - begin) - profile.settle - profile.commit - profile.observe;
        report["settles"] = json!(profile.settles);
        report["settle_ns"] = json!(profile.settle.as_nanos());
        report["commit_ns"] = json!(profile.commit.as_nanos());
        report["observe_ns"] = json!(profile.observe.as_nanos());
        report["dispatch_ns"] = json!(residual.as_nanos());
        report["validate_ns"] = json!(profile.validate.as_nanos());
        report["drive_ns"] = json!(profile.drive.as_nanos());

        drop(samples);
        drop(encoded);
        let mut repeated = Interpreter::new(design).map_err(|e| format!("{e:?}"))?;
        let (replayed, counts) = allocations::count(|| replay(&mut repeated, &rows, clocked));
        check(&rows, &names, &replayed?)?;
        report["allocations"] = json!(counts.requests);
        report["allocated_bytes"] = json!(counts.bytes);
        report
    };
    Ok(report)
}

fn repeat(case: Case, text: &str, reverse: bool) -> Result<Value, String> {
    if cfg!(feature = "profile-replay") {
        return Err("repeat requires an ordinary probe".into());
    }
    let (build, _, _) = build_case(case)?;
    let mut report = json!({"first": if reverse { "shared" } else { "fresh" }});
    for shared in [reverse, !reverse] {
        let mut rows = Vec::new();
        for _ in 0..2 {
            rows.push(run(&build, text, shared)?);
        }
        report[if shared { "shared" } else { "fresh" }] = Value::Array(rows);
    }
    Ok(report)
}

fn main() -> Result<(), String> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    let [input, vectors, flags @ ..] = args.as_slice() else {
        return Err(
            "usage: profile_replay case.json vectors.jsonl [--repeat|--repeat-reverse]".into(),
        );
    };
    let read = |file: &str| fs::read_to_string(file).map_err(|e| format!("{file} {e}"));
    let case = serde_json::from_str(&read(input)?).map_err(|e| format!("{input} {e}"))?;
    let text = read(vectors)?;
    let report = match flags {
        [] => measure(case, &text)?,
        [flag] if flag == "--repeat" || flag == "--repeat-reverse" => {
            repeat(case, &text, flag == "--repeat-reverse")?
        }
        _ => return Err("expected --repeat or --repeat-reverse".into()),
    };
    println!("{report}");
    Ok(())
}

#[cfg(test)]
#[path = "profile_replay/tests.rs"]
mod tests;
