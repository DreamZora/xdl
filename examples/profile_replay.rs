//! cargo run --locked --release --example profile_replay -- case.json vectors.jsonl
//! Use --features profile-replay in a separate build for diagnostic breakdowns.
//! A case has sources (top first) and params. Every input must include a full
//! expect map, plus before for all clocked samples after the first reset.
use serde::de::{self, Deserializer, MapAccess, Visitor};
use serde_json::{json, value::RawValue, Number, Value};
use std::{collections::BTreeMap, fmt, fs, io::Write, time::Instant};
use xdl::{
    project::Project,
    sim::{Interpreter, Sample, Values},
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

fn replay(
    sim: &mut Interpreter,
    inputs: &[Vector],
    samples: &mut Vec<Sample>,
) -> Result<(), String> {
    for (i, row) in inputs.iter().enumerate() {
        samples.push(
            sim.step(&row.inputs)
                .map_err(|e| format!("sample {} {e:?}", i + 1))?,
        );
    }
    Ok(())
}

fn check(inputs: &[Vector], samples: &[Sample]) -> Result<(), String> {
    if inputs.len() != samples.len() {
        return Err("sample count mismatch".into());
    }
    for (i, (row, sample)) in inputs.iter().zip(samples).enumerate() {
        for (phase, expected, actual) in [
            ("before", row.before.as_ref(), sample.before.as_ref()),
            ("after", Some(&row.expect), Some(&sample.after)),
        ] {
            if expected != actual {
                return Err(format!(
                    "sample {} {phase} expected={expected:?} actual={actual:?} inputs={:?}",
                    i + 1,
                    row.inputs
                ));
            }
        }
    }
    Ok(())
}

fn numbers(pins: &Values) -> Value {
    Value::Object(
        pins.iter()
            .map(|(pin, value)| {
                (
                    pin.clone(),
                    Value::Number(value.to_string().parse::<Number>().unwrap()),
                )
            })
            .collect(),
    )
}

fn encode(samples: &[Sample]) -> Vec<u8> {
    let mut out = Vec::new();
    for (i, sample) in samples.iter().enumerate() {
        let row = json!({"sample":i+1, "before":sample.before.as_ref().map(numbers),
                         "after":numbers(&sample.after)});
        writeln!(out, "{row}").unwrap();
    }
    let n = samples.len();
    let end = json!({"engine":"interpreter", "status":"ok","samples":n, "checked":n});
    writeln!(out, "{end}").unwrap();
    out
}

fn measure(case: Case, text: &str) -> Result<Value, String> {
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
    let built = Instant::now();
    let design = build.simulation_design().map_err(|e| format!("{e:?}"))?;
    let mut sim = Interpreter::new(&design).map_err(|e| format!("{e:?}"))?;
    let ready = Instant::now();
    let rows = decode(text)?;
    let decoded = Instant::now();

    // Preallocate only the outer buffer. All step output maps and data
    // allocations are part of kernel time. Retain both edge observations.
    let mut samples = Vec::with_capacity(rows.len());
    let begin = Instant::now();
    replay(&mut sim, &rows, &mut samples)?;
    let stop = Instant::now();
    check(&rows, &samples)?;
    let checked = Instant::now();
    let encoded = encode(&samples);
    let end = Instant::now();
    let report = json!({
        "instrumented": cfg!(feature = "profile-replay"),
        "samples": samples.len(),
        "nodes": design.nodes.len(),
        "build_ns": (built-start).as_nanos(),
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

        let mut repeated = Interpreter::new(&design).map_err(|e| format!("{e:?}"))?;
        samples.clear();
        let (status, counts) = allocations::count(|| replay(&mut repeated, &rows, &mut samples));
        status?;
        check(&rows, &samples)?;
        report["allocations"] = json!(counts.requests);
        report["allocated_bytes"] = json!(counts.bytes);
        report
    };
    Ok(report)
}

fn main() -> Result<(), String> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    let [input, vectors] = args.as_slice() else {
        return Err("usage: profile_replay case.json vectors.jsonl".into());
    };
    let read = |file: &str| fs::read_to_string(file).map_err(|e| format!("{file} {e}"));
    let case = serde_json::from_str(&read(input)?).map_err(|e| format!("{input} {e}"))?;
    println!("{}", measure(case, &read(vectors)?)?);
    Ok(())
}

#[cfg(test)]
#[path = "profile_replay/tests.rs"]
mod tests;
