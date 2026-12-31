//! Build with python3 -m experiments.stage74probe. Each process measures one case.
#[allow(dead_code)]
#[path = "profile_replay/common.rs"]
mod common;

use common::{check, decode, encode, replay, Captures, Vector};
use serde_json::{json, Number};
use std::{
    collections::BTreeMap,
    fs,
    io::{self, Write},
    time::Instant,
};
use xumi::{
    project::Project,
    sim::{EventInterpreter, Values},
};

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    top: String,
    libs: Vec<String>,
    params: BTreeMap<String, Number>,
    images: BTreeMap<String, String>,
    events: bool,
}

// Only the isolated copy has counters. Never report a zero profile by accident.
fn phases() -> Result<[u128; 3], String> {
    Err("build with python3 -m experiments.stage74probe".into())
}

fn events(sim: &mut EventInterpreter, rows: &[Vector]) -> Result<Captures, String> {
    let width = sim.outputs().len();
    let mut values = Vec::new();
    values
        .try_reserve_exact(rows.len().checked_mul(width).ok_or("trace too wide")?)
        .map_err(|e| format!("cannot reserve events: {e}"))?;
    for (i, row) in rows.iter().enumerate() {
        let slots = sim
            .event_slots(&row.inputs)
            .map_err(|e| format!("event {} {e:?}", i + 1))?;
        for value in slots {
            values.push(
                value
                    .clone()
                    .ok_or_else(|| format!("event {} unknown output", i + 1))?,
            );
        }
    }
    Ok(Captures {
        values,
        has_before: vec![false; rows.len()],
    })
}

fn encode_events(names: &[&str], captures: &Captures) -> Vec<u8> {
    let mut out = Vec::new();
    let n = captures.has_before.len();
    for i in 0..n {
        let values = &captures.values[i * names.len()..(i + 1) * names.len()];
        let after: BTreeMap<_, Number> = names
            .iter()
            .zip(values)
            .map(|(name, v)| (name, v.to_string().parse().unwrap()))
            .collect();
        let line = json!({"after": after, "event": i+1});
        writeln!(out, "{line}").unwrap();
    }
    let end = json!({"engine":"interpreter", "status":"ok","events":n, "checked":n});
    writeln!(out, "{end}").unwrap();
    out
}

fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [input, vectors] = args.as_slice() else {
        return Err("usage: stage74 case.json checked.jsonl".into());
    };
    let begin = Instant::now();
    let read = |file: &str| fs::read_to_string(file).map_err(|e| format!("{file} {e}"));
    let case: Case = serde_json::from_str(&read(input)?).map_err(|e| e.to_string())?;
    let mut sources = BTreeMap::new();
    for file in std::iter::once(&case.top).chain(&case.libs) {
        if sources.insert(file.clone(), read(file)?).is_some() {
            return Err(format!("duplicate source {file}"));
        }
    }
    let mut images = BTreeMap::new();
    for (key, path) in case.images {
        images.insert(key, read(&path)?);
    }
    let mut params = Values::new();
    for (key, number) in case.params {
        let n = number
            .to_string()
            .parse()
            .map_err(|_| format!("bad parameter {key}"))?;
        params.insert(key, n);
    }
    let text = read(vectors)?;
    let mut project = Project::default();
    let loaded = Instant::now();
    let build = project
        .build_with_images(&sources, &case.top, &params, &[], &images)
        .map_err(|e| format!("{e:?}"))?;
    let built = Instant::now();
    let [parse, specialize, graph] = phases()?;
    let plan = build.simulation_plan().map_err(|e| format!("{e:?}"))?;
    let planned = Instant::now();
    let rows = decode(&text)?;
    let decoded = Instant::now();
    let mut explicit;
    let mut implicit;
    let names: Vec<_>;
    let ready;
    let samples;
    if case.events {
        explicit = plan.event_interpreter().map_err(|e| format!("{e:?}"))?;
        names = explicit.outputs().map(|p| p.name.as_str()).collect();
        ready = Instant::now();
        samples = events(&mut explicit, &rows)?;
    } else {
        implicit = plan.interpreter().map_err(|e| format!("{e:?}"))?;
        names = implicit.outputs().map(|p| p.name.as_str()).collect();
        ready = Instant::now();
        samples = replay(&mut implicit, &rows, !plan.design().domains.is_empty())?;
    }
    let ran = Instant::now();
    check(&rows, &names, &samples)?;
    let checked = Instant::now();
    let output = if case.events {
        encode_events(&names, &samples)
    } else {
        encode("interpreter", &names, &samples)
    };
    let encoded = Instant::now();
    let mut stdout = io::stdout().lock();
    stdout
        .write_all(&output)
        .and_then(|_| stdout.flush())
        .map_err(|e| e.to_string())?;
    let written = Instant::now();
    let report = json!({
        "read_ns": (loaded-begin).as_nanos(),
        "build_ns": (built-loaded).as_nanos(),
        "parse_ns":parse, "specialize_ns":specialize, "graph_ns":graph,
        "plan_ns": (planned-built).as_nanos(),
        "decode_ns": (decoded-planned).as_nanos(),
        "init_ns": (ready-decoded).as_nanos(),
        "kernel_ns": (ran-ready).as_nanos(),
        "check_ns": (checked-ran).as_nanos(),
        "encode_ns": (encoded-checked).as_nanos(),
        "write_ns": (written-encoded).as_nanos(),
    });
    eprintln!("{report}");
    Ok(())
}
