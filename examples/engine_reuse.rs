//! engine_reuse case.json checked.jsonl interpreter|orc REPEATS
//! One engine per process, one cold run and fresh state on every plan hit.
//! Send each checked trace to stdout. Only the timing record goes to stderr.
#[path = "profile_replay/common.rs"]
mod common;

use common::{build_case, check, decode, encode, replay, Captures, Case};
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::{
    fs,
    io::{self, Write},
    time::Instant,
};
use xdl::{ir::Role, sim::OrcTrace};

#[derive(serde::Serialize)]
struct Run {
    reused: bool,
    init_ns: u128,
    kernel_ns: u128,
    convert_ns: u128,
    check_ns: u128,
    encode_ns: u128,
    write_ns: u128,
    total_ns: u128,
    encoded_bytes: usize,
}

// Convert native output to the same captures consumed by the interpreter's
// checker and encoder. Never infer the presence of before from the reference.
fn convert(trace: &OrcTrace, width: usize) -> Result<Captures, String> {
    let mut values = Vec::new();
    let mut has_before = Vec::with_capacity(trace.len());
    let phases = if trace.len() > 1 && trace.before(1).is_some() {
        2 * trace.len() - 1
    } else {
        trace.len()
    };
    values
        .try_reserve_exact(phases.checked_mul(width).ok_or("trace too wide")?)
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

fn measure(
    case: Case,
    text: &str,
    engine: &str,
    repeats: usize,
    out: &mut impl Write,
) -> Result<Value, String> {
    if cfg!(feature = "profile-replay") {
        return Err("engine comparisons require an uninstrumented interpreter".into());
    }
    if repeats < 2 {
        return Err("at least two runs required".into());
    }
    let native = match engine {
        "interpreter" => false,
        "orc" => true,
        _ => return Err("expected interpreter or orc".into()),
    };
    let (build, start, built) = build_case(case)?;
    let plan = build.simulation_plan().map_err(|e| format!("{e:?}"))?;
    let design = plan.design();
    let names: Vec<_> = design
        .signals
        .iter()
        .filter(|s| matches!(s.role, Role::Output { .. }))
        .map(|s| s.name.as_str())
        .collect();
    let clocked = !design.domains.is_empty();
    let ready = Instant::now();
    let rows = decode(text)?;
    let decoded = Instant::now();

    let mut runs = Vec::new();
    let mut packed = None;
    let mut prepare_ns = 0;
    let mut jit = None;
    for i in 0..repeats {
        let reused = if native {
            plan.has_orc()
        } else {
            plan.has_program(false)
        };
        if reused != (i != 0) {
            return Err(format!("unexpected plan reuse on run {}", i + 1));
        }
        let begin = Instant::now();
        let (init_ns, kernel_ns, convert_ns, samples) = if native {
            let mut sim = plan.orc().map_err(|e| format!("{e:?}"))?;
            let initialized = Instant::now();
            if !reused {
                jit = Some(sim.timings());
                let packing = Instant::now();
                packed = Some(
                    sim.prepare(rows.iter().map(|row| &row.inputs))
                        .map_err(|e| format!("{e:?}"))?,
                );
                prepare_ns = packing.elapsed().as_nanos();
            }
            let inputs = packed.as_ref().ok_or("missing packed inputs")?;
            let kernel = Instant::now();
            let trace = sim.replay(inputs).map_err(|e| format!("{e:?}"))?;
            let ran = Instant::now();
            let samples = convert(&trace, names.len())?;
            (
                (initialized - begin).as_nanos(),
                (ran - kernel).as_nanos(),
                ran.elapsed().as_nanos(),
                samples,
            )
        } else {
            let mut sim = plan.interpreter().map_err(|e| format!("{e:?}"))?;
            let initialized = Instant::now();
            let samples = replay(&mut sim, &rows, clocked)?;
            (
                (initialized - begin).as_nanos(),
                initialized.elapsed().as_nanos(),
                0,
                samples,
            )
        };
        let checking = Instant::now();
        check(&rows, &names, &samples)?;
        let checked = Instant::now();
        let bytes = encode(engine, &names, &samples);
        let encoded = Instant::now();
        out.write_all(&bytes)
            .and_then(|_| out.flush())
            .map_err(|e| e.to_string())?;
        let written = Instant::now();
        let encoded_bytes = bytes.len();
        drop((bytes, samples));
        runs.push(Run {
            reused,
            init_ns,
            kernel_ns,
            convert_ns,
            check_ns: (checked - checking).as_nanos(),
            encode_ns: (encoded - checked).as_nanos(),
            write_ns: (written - encoded).as_nanos(),
            total_ns: begin.elapsed().as_nanos(),
            encoded_bytes,
        });
    }
    Ok(json!({
        "engine": engine, "llvm": env!("XDL_LLVM_VERSION"),
        "instrumented": cfg!(feature = "profile-replay"),
        "samples": rows.len(), "repeats": repeats, "nodes": design.nodes.len(),
        "build_ns": (built - start).as_nanos(), "model_ns": (ready - built).as_nanos(),
        "decode_ns": (decoded - ready).as_nanos(), "prepare_ns": prepare_ns,
        "lower_ns": jit.map_or(0, |t| t.lower_ns), "parse_ns": jit.map_or(0, |t| t.parse_ns),
        "optimize_ns": jit.map_or(0, |t| t.optimize_ns), "compile_ns": jit.map_or(0, |t| t.compile_ns),
        "runs": runs,
    }))
}

fn main() -> Result<(), String> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    let [input, vectors, engine, count] = args.as_slice() else {
        return Err("usage: engine_reuse case.json checked.jsonl interpreter|orc REPEATS".into());
    };
    let repeats = count
        .parse::<usize>()
        .ok()
        .filter(|_| count.bytes().all(|byte| byte.is_ascii_digit()))
        .ok_or("expected decimal repeat count")?;
    let read = |file: &str| fs::read_to_string(file).map_err(|e| format!("{file} {e}"));
    let case = serde_json::from_str(&read(input)?).map_err(|e| format!("{input} {e}"))?;
    let report = measure(
        case,
        &read(vectors)?,
        engine,
        repeats,
        &mut io::stdout().lock(),
    )?;
    eprintln!("{report}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn counter() -> Case {
        Case {
            images: Default::default(),
            sources: vec![format!(
                "{}/examples/counter/next.xdl",
                env!("CARGO_MANIFEST_DIR")
            )],
            params: [("W".into(), 8u32.into())].into(),
        }
    }

    const INPUTS: &str = r#"{"inputs":{"rst":1,"clear":0,"enable":0},"expect":{"value":0}}
{"inputs":{"rst":0,"clear":0,"enable":1},"before":{"value":0},"expect":{"value":1}}
{"inputs":{"rst":1,"clear":0,"enable":0},"before":{"value":1},"expect":{"value":0}}
{"inputs":{"rst":0,"clear":0,"enable":1},"before":{"value":0},"expect":{"value":1}}"#;

    #[test]
    fn each_hit_resets_and_delivers_an_independently_checked_trace() {
        for engine in ["interpreter", "orc"] {
            let mut out = Vec::new();
            let result = measure(counter(), INPUTS, engine, 4, &mut out);
            if cfg!(feature = "profile-replay") {
                assert!(result.unwrap_err().contains("uninstrumented"));
                assert!(out.is_empty());
                continue;
            }
            let report = result.unwrap();
            let want = r#"{"after":{"value":0},"before":null,"sample":1}
{"after":{"value":1},"before":{"value":0},"sample":2}
{"after":{"value":0},"before":{"value":1},"sample":3}
{"after":{"value":1},"before":{"value":0},"sample":4}
{"checked":4,"engine":"ENGINE","samples":4,"status":"ok"}
"#
            .replace("ENGINE", engine);
            assert_eq!(out, want.repeat(4).as_bytes());
            assert_eq!(report["engine"], engine);
            assert_eq!(report["samples"], 4);
            assert_eq!(report["repeats"], 4);
            assert_eq!(report["instrumented"], false);
            let runs = report["runs"].as_array().unwrap();
            assert_eq!(runs.len(), 4);
            let jit: u64 = ["lower_ns", "parse_ns", "optimize_ns", "compile_ns"]
                .iter()
                .map(|key| report[key].as_u64().unwrap())
                .sum();
            assert!(jit <= runs[0]["init_ns"].as_u64().unwrap());
            let prepare = report["prepare_ns"].as_u64().unwrap();
            if engine == "interpreter" {
                assert_eq!((jit, prepare), (0, 0));
            }
            for (i, run) in runs.iter().enumerate() {
                assert_eq!(run["reused"], i > 0);
                assert_eq!(run["encoded_bytes"], want.len());
                let parts: u64 = [
                    "init_ns",
                    "kernel_ns",
                    "convert_ns",
                    "check_ns",
                    "encode_ns",
                    "write_ns",
                ]
                .iter()
                .map(|key| run[key].as_u64().unwrap())
                .sum();
                let pack = if i == 0 { prepare } else { 0 };
                assert!(parts + pack <= run["total_ns"].as_u64().unwrap());
            }
        }
    }

    #[test]
    #[cfg(not(feature = "profile-replay"))]
    fn invalid_experiment_or_bad_reference_cannot_produce_a_success() {
        let mut out = Vec::new();
        assert!(measure(counter(), INPUTS, "unknown", 2, &mut out).is_err());
        assert!(measure(counter(), INPUTS, "orc", 1, &mut out).is_err());
        let wrong = INPUTS.replace(r#""before":{"value":1}"#, r#""before":{"value":0}"#);
        for engine in ["interpreter", "orc"] {
            let error = measure(counter(), &wrong, engine, 2, &mut out).unwrap_err();
            assert!(error.contains("sample 3 before"));
            let mut short = &mut [0u8; 3][..];
            assert!(measure(counter(), INPUTS, engine, 2, &mut short).is_err());
        }
        assert!(out.is_empty());
    }
}
