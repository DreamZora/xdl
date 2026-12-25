//! cargo run --locked --release --example profile_replay -- case.json vectors.jsonl
//! Use --features profile-replay in a separate build for diagnostic breakdowns.
//! A case has sources (top first) and params. Every input must include a full
//! expect map, plus before for all clocked samples after the first reset.
use num_bigint::BigUint;
use serde::de::{self, Deserializer, MapAccess, Visitor};
use serde_json::{json, value::RawValue, Number, Value};
use std::{collections::BTreeMap, fmt, fs, io::Write, time::Instant};
use xdl::{
    project::{Build, Project},
    sim::{Interpreter, Values},
};

#[cfg(feature = "profile-replay")]
#[path = "profile_replay/allocations.rs"]
mod allocations;

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    sources: Vec<String>,
    #[serde(deserialize_with = "pins")]
    params: Values,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Vector {
    #[serde(deserialize_with = "pins")]
    inputs: Values,
    #[serde(default, deserialize_with = "before")]
    before: Option<Values>,
    #[serde(deserialize_with = "pins")]
    expect: Values,
}

fn before<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Values>, D::Error> {
    pins(d).map(Some)
}

// As in the CLI, use exact decimal input including widths beyond u64.
// Deserializing directly into a map would silently drop duplicate keys.
fn pins<'de, D: Deserializer<'de>>(d: D) -> Result<Values, D::Error> {
    struct Pins;
    impl<'de> Visitor<'de> for Pins {
        type Value = Values;
        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("a map of unsigned values")
        }
        fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Values, M::Error> {
            let mut values = Values::new();
            while let Some((name, raw)) = map.next_entry::<String, &RawValue>()? {
                let text = raw.get();
                if !text.bytes().all(|c| c.is_ascii_digit()) {
                    return Err(de::Error::custom(format!(
                        "invalid unsigned value for {name}"
                    )));
                }
                let value = text.parse().map_err(de::Error::custom)?;
                if values.insert(name.clone(), value).is_some() {
                    return Err(de::Error::custom(format!("duplicate {name}")));
                }
            }
            Ok(values)
        }
    }
    d.deserialize_map(Pins)
}

fn decode(text: &str) -> Result<Vec<Vector>, String> {
    let mut rows = Vec::new();
    for (i, line) in text.lines().enumerate() {
        if !line.trim_start().starts_with('{') {
            return Err(format!("sample {} expected JSON object", i + 1));
        }
        rows.push(serde_json::from_str(line).map_err(|e| format!("sample {} {e}", i + 1))?);
    }
    if rows.is_empty() {
        return Err("empty vector stream".into());
    }
    Ok(rows)
}

// Values are stored in declaration order, one after slice followed by
// the optional before slice. Presence comes from the simulator, never
// from the reference rows. A zero-output module still has sample markers.
struct Captures {
    values: Vec<BigUint>,
    has_before: Vec<bool>,
}

impl Captures {
    fn iter(&self, width: usize) -> impl Iterator<Item = (Option<&[BigUint]>, &[BigUint])> {
        let mut slots = self.values.as_slice();
        self.has_before.iter().map(move |&present| {
            let (after, rest) = slots.split_at(width);
            let (before, rest) = rest.split_at(if present { width } else { 0 });
            slots = rest;
            (present.then_some(before), after)
        })
    }
}

fn replay(sim: &mut Interpreter, inputs: &[Vector], clocked: bool) -> Result<Captures, String> {
    let width = sim.outputs().len();
    // Reserve the complete trace here, inside both the timing and allocation
    // boundaries. The extra slice is scratch space for an absent before.
    let slices = if clocked {
        2 * inputs.len()
    } else {
        inputs.len() + 1
    };
    let mut values = Vec::new();
    values
        .try_reserve_exact(slices.checked_mul(width).ok_or("trace too wide")?)
        .map_err(|e| format!("cannot reserve trace: {e}"))?;
    let mut has_before = Vec::with_capacity(inputs.len());
    for (i, row) in inputs.iter().enumerate() {
        let start = values.len();
        values.resize(start + 2 * width, BigUint::ZERO);
        let (after, before) = values[start..].split_at_mut(width);
        let present = sim
            .step_into(&row.inputs, before, after)
            .map_err(|e| format!("sample {} {e:?}", i + 1))?;
        has_before.push(present);
        if !present {
            values.truncate(start + width);
        }
    }
    Ok(Captures { values, has_before })
}

fn check(inputs: &[Vector], names: &[&str], samples: &Captures) -> Result<(), String> {
    if inputs.len() != samples.has_before.len() {
        return Err("sample count mismatch".into());
    }
    for (i, (row, (before, after))) in inputs.iter().zip(samples.iter(names.len())).enumerate() {
        for (phase, expected, actual) in [
            ("before", row.before.as_ref(), before),
            ("after", Some(&row.expect), Some(after)),
        ] {
            let matches = match (expected, actual) {
                (None, None) => true,
                (Some(want), Some(pins)) => {
                    want.len() == names.len()
                        && names
                            .iter()
                            .zip(pins)
                            .all(|(name, v)| want.get(*name) == Some(v))
                }
                _ => false,
            };
            if !matches {
                let observed =
                    actual.map(|pins| names.iter().copied().zip(pins).collect::<BTreeMap<_, _>>());
                return Err(format!(
                    "sample {} {phase} expected={expected:?} actual={observed:?} inputs={:?}",
                    i + 1,
                    row.inputs
                ));
            }
        }
    }
    Ok(())
}

// Keep JSON encoding separate from the measured capture and reference check.
// serde_json orders the object keys independently of output slot order.
fn numbers(names: &[&str], pins: &[BigUint]) -> Value {
    Value::Object(
        names
            .iter()
            .zip(pins)
            .map(|(pin, value)| {
                (
                    (*pin).to_owned(),
                    Value::Number(value.to_string().parse::<Number>().unwrap()),
                )
            })
            .collect(),
    )
}

fn encode(names: &[&str], samples: &Captures) -> Vec<u8> {
    let mut out = Vec::new();
    for (i, (before, after)) in samples.iter(names.len()).enumerate() {
        let row = json!({"sample":i+1, "before":before.map(|pins| numbers(names, pins)),
                         "after":numbers(names, after)});
        writeln!(out, "{row}").unwrap();
    }
    let n = samples.has_before.len();
    let end = json!({"engine":"interpreter", "status":"ok","samples":n, "checked":n});
    writeln!(out, "{end}").unwrap();
    out
}

fn build_case(case: Case) -> Result<(Build, Instant, Instant), String> {
    let top = case.sources.first().ok_or("missing top file")?;
    let mut sources = BTreeMap::new();
    for path in &case.sources {
        let data = fs::read_to_string(path).map_err(|e| format!("{path} {e}"))?;
        if sources.insert(path.clone(), data).is_some() {
            return Err(format!("duplicate source {path}"));
        }
    }
    let mut project = Project::default();
    let start = Instant::now();
    let build = project
        .build(&sources, top, &case.params)
        .map_err(|e| format!("{e:?}"))?;
    Ok((build, start, Instant::now()))
}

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
    let encoded = encode(&names, &samples);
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
