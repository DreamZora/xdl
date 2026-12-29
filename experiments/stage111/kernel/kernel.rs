//! Uninstrumented plan replay, with independent checks outside each kernel interval.
#[allow(dead_code)]
#[path = "profile_replay/common.rs"]
mod common;

use common::{build_case, check, decode, replay, Captures, Case, Vector};
use serde_json::{json, Number};
use std::{collections::BTreeMap, fs, time::Instant};
use xdl::{
    ir::Role,
    sim::{EventInterpreter, Values},
};

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    sources: Vec<String>,
    params: BTreeMap<String, Number>,
    events: bool,
}

fn capture_events(sim: &mut EventInterpreter, rows: &[Vector]) -> Result<Captures, String> {
    let mut values = Vec::with_capacity(rows.len() * sim.outputs().len());
    for (i, row) in rows.iter().enumerate() {
        let outputs = sim
            .event_slots(&row.inputs)
            .map_err(|e| format!("event {}: {e:?}", i + 1))?;
        for value in outputs {
            values.push(
                value
                    .clone()
                    .ok_or_else(|| format!("event {} has unknown output", i + 1))?,
            );
        }
    }
    Ok(Captures {
        values,
        has_before: vec![false; rows.len()],
    })
}

#[cfg(feature = "llvm-orc")]
fn unpack(trace: &xdl::sim::OrcTrace) -> Captures {
    use num_bigint::BigUint;
    let mut values = Vec::new();
    let mut has_before = Vec::with_capacity(trace.len());
    for i in 0..trace.len() {
        let before = trace.before(i);
        has_before.push(before.is_some());
        values.extend(trace.after(i).iter().copied().map(BigUint::from));
        if let Some(pins) = before {
            values.extend(pins.iter().copied().map(BigUint::from));
        }
    }
    Captures { values, has_before }
}

fn timed<T, E: std::fmt::Debug>(run: impl FnOnce() -> Result<T, E>) -> Result<(T, u128), String> {
    let start = Instant::now();
    let result = run().map_err(|err| format!("{err:?}"))?;
    Ok((result, start.elapsed().as_nanos()))
}

fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [input, vectors, engine] = args.as_slice() else {
        return Err("usage: kernel case.json vectors.jsonl interpreter|orc".into());
    };
    let read = |path: &str| fs::read_to_string(path).map_err(|e| format!("{path}: {e}"));
    let Input {
        sources,
        params,
        events,
    } = serde_json::from_str(&read(input)?).map_err(|e| format!("{input}: {e}"))?;
    let mut values = Values::new();
    for (key, raw) in params {
        let value = raw
            .to_string()
            .parse()
            .map_err(|_| format!("bad parameter {key}"))?;
        values.insert(key, value);
    }
    let (build, start, built) = build_case(Case {
        sources,
        params: values,
    })?;
    let (plan, plan_ns) = timed(|| build.simulation_plan())?;
    let design = plan.design();
    let names: Vec<_> = design
        .signals
        .iter()
        .filter(|signal| matches!(signal.role, Role::Output { .. }))
        .map(|signal| signal.name.as_str())
        .collect();
    let text = read(vectors)?;
    let (rows, decode_ns) = timed(|| decode(&text))?;

    let mut init_ns = [0; 2];
    let mut kernel_ns = [0; 2];
    let mut check_ns = [0; 2];
    #[cfg(not(feature = "llvm-orc"))]
    let prepare_ns = 0;
    #[cfg(feature = "llvm-orc")]
    let (mut packed, mut prepare_ns) = (None, 0);
    for i in 0..2 {
        match engine.as_str() {
            "interpreter" => {
                if plan.has_program(events) != (i == 1) {
                    return Err("unexpected interpreter plan reuse".into());
                }
                let (captures, elapsed) = if events {
                    let (mut sim, init) = timed(|| plan.event_interpreter())?;
                    init_ns[i] = init;
                    timed(|| capture_events(&mut sim, &rows))?
                } else {
                    let (mut sim, init) = timed(|| plan.interpreter())?;
                    init_ns[i] = init;
                    timed(|| replay(&mut sim, &rows, !design.domains.is_empty()))?
                };
                kernel_ns[i] = elapsed;
                check_ns[i] = timed(|| check(&rows, &names, &captures))?.1;
            }
            #[cfg(feature = "llvm-orc")]
            "orc" if !events => {
                if plan.has_orc() != (i == 1) {
                    return Err("unexpected ORC plan reuse".into());
                }
                let (mut sim, init) = timed(|| plan.orc())?;
                init_ns[i] = init;
                if i == 0 {
                    let (pins, packing) =
                        timed(|| sim.prepare(rows.iter().map(|row| &row.inputs)))?;
                    prepare_ns = packing;
                    packed = Some(pins);
                }
                let pins = packed.as_ref().ok_or("missing ORC input batch")?;
                let (trace, elapsed) = timed(|| sim.replay(pins))?;
                kernel_ns[i] = elapsed;
                check_ns[i] = timed(|| check(&rows, &names, &unpack(&trace)))?.1;
            }
            "orc" => return Err("ORC requires an LLVM build and implicit samples".into()),
            _ => return Err("expected interpreter or orc".into()),
        }
    }
    println!(
        "{}",
        json!({
            "engine": engine, "events": events, "nodes": design.nodes.len(), "samples": rows.len(),
            "build_ns": (built - start).as_nanos(), "plan_ns": plan_ns, "decode_ns": decode_ns,
            "init_ns": init_ns[0], "reused_init_ns": init_ns[1], "prepare_ns": prepare_ns,
            "first_ns": kernel_ns[0], "reused_ns": kernel_ns[1],
            "first_check_ns": check_ns[0], "reused_check_ns": check_ns[1]
        })
    );
    Ok(())
}
