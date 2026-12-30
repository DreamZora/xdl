//! cargo run --release --locked --features llvm-orc --example orc_replay -- case.json checked.jsonl [--reverse]
//! One process, one checked design, one stream. The first ORC call always
//! executes the whole stream. No warm-up or file I/O in the measured stages.
#[path = "profile_replay/common.rs"]
mod common;

use common::{build_case, check, decode, encode, replay, Captures, Case, Vector};
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::{fs, time::Instant};
use xdl::sim::{Interpreter, Orc, OrcInputs, OrcTrace, SimulationPlan};

fn interpreter(
    plan: &SimulationPlan,
    rows: &[Vector],
    report: &mut Value,
) -> Result<Vec<u8>, String> {
    let start = Instant::now();
    // Compile a private program even if another engine has used this plan.
    let mut sim = Interpreter::new(plan.design()).map_err(|e| format!("{e:?}"))?;
    let names: Vec<_> = sim.outputs().map(|p| p.name.as_str()).collect();
    let clocked = !plan.design().domains.is_empty();
    let ready = Instant::now();
    let samples = replay(&mut sim, rows, clocked)?;
    let ran = Instant::now();
    check(rows, &names, &samples)?;
    let checked = Instant::now();
    let encoded = encode("interpreter", &names, &samples);
    let end = Instant::now();

    report["interpreter_ns"] = json!((ready - start).as_nanos());
    report["interpreter_kernel_ns"] = json!((ran - ready).as_nanos());
    report["interpreter_check_ns"] = json!((checked - ran).as_nanos());
    report["interpreter_encode_ns"] = json!((end - checked).as_nanos());
    report["encoded_bytes"] = json!(encoded.len());
    Ok(encoded)
}

// Restore the interpreter's declaration-order, arbitrary-precision captures
// before running the common checker. Only the engine decides before presence.
fn convert(trace: &OrcTrace, width: usize) -> Result<Captures, String> {
    let mut has_before = Vec::with_capacity(trace.len());
    let mut values = Vec::new();
    let slices = if trace.len() > 1 && trace.before(1).is_some() {
        2 * trace.len() - 1
    } else {
        trace.len()
    };
    values
        .try_reserve_exact(slices.checked_mul(width).ok_or("trace too wide")?)
        .map_err(|e| format!("cannot reserve converted trace: {e}"))?;
    for i in 0..trace.len() {
        let before = trace.before(i);
        has_before.push(before.is_some());
        for pins in [Some(trace.after(i)), before].into_iter().flatten() {
            if pins.len() != width {
                return Err(format!("sample {} wrong ORC output count", i + 1));
            }
            values.extend(pins.iter().copied().map(BigUint::from));
        }
    }
    Ok(Captures { values, has_before })
}

fn native_run(
    mut sim: Orc<'_>,
    inputs: &OrcInputs<'_>,
    names: &[&str],
    rows: &[Vector],
    report: &mut Value,
    repeat: bool,
) -> Result<Vec<u8>, String> {
    let start = Instant::now();
    let trace = sim.replay(inputs).map_err(|e| format!("{e:?}"))?;
    let ran = Instant::now();
    let samples = convert(&trace, names.len())?;
    let converted = Instant::now();
    check(rows, names, &samples)?;
    let checked = Instant::now();
    let encoded = encode("orc", names, &samples);
    let end = Instant::now();

    let prefix = if repeat { "repeat_" } else { "" };
    report[if repeat { "repeat_ns" } else { "first_ns" }] = json!((ran - start).as_nanos());
    report[format!("{prefix}convert_ns")] = json!((converted - ran).as_nanos());
    report[format!("{prefix}check_ns")] = json!((checked - converted).as_nanos());
    report[format!("{prefix}encode_ns")] = json!((end - checked).as_nanos());
    Ok(encoded)
}

fn orc(plan: &SimulationPlan, rows: &[Vector], report: &mut Value) -> Result<Vec<u8>, String> {
    if plan.has_orc() || plan.has_program(false) {
        return Err("expected a cold ORC plan".into());
    }
    let start = Instant::now();
    let sim = plan.orc().map_err(|e| format!("{e:?}"))?;
    let names: Vec<_> = sim.outputs().map(|p| p.name.as_str()).collect();
    let ready = Instant::now();
    let inputs = sim
        .prepare(rows.iter().map(|row| &row.inputs))
        .map_err(|e| format!("{e:?}"))?;
    let prepared = Instant::now();
    let timings = sim.timings();
    let first = native_run(sim, &inputs, &names, rows, report, false)?;

    // Reuse the executable and packed inputs only, including for a stream
    // that ends with a nonzero register or contains multiple resets.
    if !plan.has_orc() {
        return Err("expected a cached ORC plan".into());
    }
    let reuse = Instant::now();
    let sim = plan.orc().map_err(|e| format!("{e:?}"))?;
    let reused = Instant::now();
    let second = native_run(sim, &inputs, &names, rows, report, true)?;
    if first != second {
        return Err("reused ORC plan changed the encoded replay".into());
    }

    report["orc_ns"] = json!((ready - start).as_nanos());
    report["lower_ns"] = json!(timings.lower_ns);
    report["parse_ns"] = json!(timings.parse_ns);
    report["optimize_ns"] = json!(timings.optimize_ns);
    report["compile_ns"] = json!(timings.compile_ns);
    report["prepare_ns"] = json!((prepared - ready).as_nanos());
    report["reuse_ns"] = json!((reused - reuse).as_nanos());
    report["orc_encoded_bytes"] = json!(first.len());
    Ok(first)
}

// Check all wire bytes outside the timed regions, allowing exactly the
// expected engine name in the final status record to differ.
fn observations<'a>(bytes: &'a [u8], engine: &str, n: usize) -> Result<&'a [u8], String> {
    let status = json!({"engine":engine,"samples":n,"checked":n,"status":"ok"});
    bytes
        .strip_suffix(format!("{status}\n").as_bytes())
        .ok_or_else(|| format!("invalid {engine} completion"))
}

fn measure(case: Case, text: &str, reverse: bool) -> Result<Value, String> {
    if cfg!(feature = "profile-replay") {
        return Err("ORC comparisons require an uninstrumented interpreter".into());
    }
    let (build, start, built) = build_case(case)?;
    let model = Instant::now();
    let plan = build.simulation_plan().map_err(|e| format!("{e:?}"))?;
    let ready = Instant::now();
    let rows = decode(text)?;
    let decoded = Instant::now();
    let mut report = json!({
        "first": if reverse { "orc" } else { "interpreter" },
        "instrumented": cfg!(feature = "profile-replay"),
        "llvm": env!("XDL_LLVM_VERSION"),
        "nodes": plan.design().nodes.len(),
        "samples": rows.len(),
        "build_ns": (built - start).as_nanos(),
        "model_ns": (ready - model).as_nanos(),
        "decode_ns": (decoded - ready).as_nanos(),
    });
    let (reference, jit) = if reverse {
        let jit = orc(plan, &rows, &mut report)?;
        (interpreter(plan, &rows, &mut report)?, jit)
    } else {
        let reference = interpreter(plan, &rows, &mut report)?;
        (reference, orc(plan, &rows, &mut report)?)
    };
    if observations(&reference, "interpreter", rows.len())?
        != observations(&jit, "orc", rows.len())?
    {
        return Err("encoded observations differ between engines".into());
    }
    Ok(report)
}

fn main() -> Result<(), String> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    let [input, vectors, flags @ ..] = args.as_slice() else {
        return Err("usage: orc_replay case.json checked.jsonl [--reverse]".into());
    };
    let reverse = match flags {
        [] => false,
        [flag] if flag == "--reverse" => true,
        _ => return Err("expected --reverse".into()),
    };
    let read = |file: &str| fs::read_to_string(file).map_err(|e| format!("{file} {e}"));
    let case = serde_json::from_str(&read(input)?).map_err(|e| format!("{input} {e}"))?;
    let report = measure(case, &read(vectors)?, reverse)?;
    println!("{report}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture(example: &str, width: u32) -> Case {
        Case {
            images: Default::default(),
            sources: vec![format!(
                "{}/examples/{example}/next.xdl",
                env!("CARGO_MANIFEST_DIR")
            )],
            params: [("W".to_owned(), width.into())].into(),
        }
    }

    const COUNTER: &str = r#"{"inputs":{"rst":1,"clear":0,"enable":0},"expect":{"value":0}}
{"inputs":{"rst":0,"clear":0,"enable":1},"before":{"value":0},"expect":{"value":1}}
{"inputs":{"rst":1,"clear":0,"enable":1},"before":{"value":1},"expect":{"value":0}}
{"inputs":{"rst":0,"clear":0,"enable":1},"before":{"value":0},"expect":{"value":1}}"#;

    #[test]
    fn both_orders_verify_initial_state_and_repeated_reset() {
        for reverse in [false, true] {
            let run = |rows| measure(fixture("counter", 8), rows, reverse);
            let r = run(COUNTER);
            if cfg!(feature = "profile-replay") {
                assert!(r.unwrap_err().contains("uninstrumented"));
                continue;
            }
            let r = r.unwrap();
            assert_eq!(r["first"], if reverse { "orc" } else { "interpreter" });
            assert_eq!(r["samples"], 4);
            assert_eq!(r["instrumented"], false);
            let parts: u64 = ["lower_ns", "parse_ns", "optimize_ns", "compile_ns"]
                .iter()
                .map(|key| r[key].as_u64().unwrap())
                .sum();
            assert!(parts <= r["orc_ns"].as_u64().unwrap());
            assert_eq!(
                r["encoded_bytes"],
                r["orc_encoded_bytes"].as_u64().unwrap() + 8
            );
            let wrong = COUNTER.replace(r#""before":{"value":1}"#, r#""before":{"value":0}"#);
            assert!(run(&wrong).unwrap_err().contains("sample 3 before"));
        }
    }

    #[test]
    #[cfg(not(feature = "profile-replay"))]
    fn wide_combinational_slots_round_trip_without_a_before() {
        let row = r#"{"inputs":{"a":36893488147419103231,"b":36893488147419103231,"cin":1},"expect":{"sum_out":36893488147419103231,"carry":1}}"#;
        let r = measure(fixture("adder", 65), row, true).unwrap();
        let wire = r#"{"after":{"carry":1,"sum_out":36893488147419103231},"before":null,"sample":1}
{"checked":1,"engine":"orc","samples":1,"status":"ok"}
"#;
        assert_eq!(r["orc_encoded_bytes"], wire.len());
        let wrong = row.replace(r#""carry":1"#, r#""carry":0"#);
        assert!(measure(fixture("adder", 65), &wrong, true)
            .unwrap_err()
            .contains("sample 1 after"));
    }
}
