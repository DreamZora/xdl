//! Copy to examples/stage82.rs only in a disposable snapshot.
#[allow(dead_code)]
#[path = "profile_replay/common.rs"]
mod common;

use serde_json::json;
use std::{collections::BTreeMap, fs, time::Instant};
use xdl::{project::Project, sim::Values};

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    top: String,
    libs: Vec<String>,
    images: BTreeMap<String, String>,
}

// The measuring harness targets Linux x86-64.
fn cpu() -> u128 {
    #[repr(C)]
    struct Timespec {
        sec: i64,
        nsec: i64,
    }
    unsafe extern "C" {
        fn clock_gettime(clock: i32, ts: *mut Timespec) -> i32;
    }
    let mut t = Timespec { sec: 0, nsec: 0 };
    // SAFETY: writable native timespec, CLOCK_THREAD_CPUTIME_ID on Linux.
    assert_eq!(unsafe { clock_gettime(3, &mut t) }, 0);
    t.sec as u128 * 1_000_000_000 + t.nsec as u128
}

fn peak() -> u64 {
    let status = fs::read_to_string("/proc/self/status").unwrap();
    let row = status.lines().find(|s| s.starts_with("VmHWM:")).unwrap();
    row.split_whitespace().nth(1).unwrap().parse().unwrap()
}

fn main() -> Result<(), String> {
    let start = Instant::now();
    let read = |file: &str| fs::read_to_string(file).map_err(|e| e.to_string());
    let case: Case = serde_json::from_str(&read("case.json")?).map_err(|e| e.to_string())?;
    let text = read(&std::env::args().nth(1).ok_or("missing vectors")?)?;
    let mut sources = BTreeMap::new();
    for file in std::iter::once(&case.top).chain(&case.libs) {
        if sources.insert(file.clone(), read(file)?).is_some() {
            return Err(format!("duplicate source {file}"));
        }
    }
    let mut images = BTreeMap::new();
    for (name, file) in case.images {
        images.insert(name, read(&file)?);
    }
    let mut project = Project::default();
    let loaded = Instant::now();
    let build = project
        .build_with_images(&sources, &case.top, &Values::new(), &[], &images)
        .map_err(|e| format!("{e:?}"))?;
    let built = Instant::now();
    let plan = build.simulation_plan().map_err(|e| format!("{e:?}"))?;
    let planned = Instant::now();
    let rows = common::decode(&text)?;
    let decoded = Instant::now();
    let mut sim = plan.event_interpreter().map_err(|e| format!("{e:?}"))?;
    let names: Vec<_> = sim.outputs().map(|p| p.name.as_str()).collect();
    let width = names.len();
    let count = rows.len().checked_mul(width).ok_or("trace too wide")?;
    let mut trace = Vec::with_capacity(count);
    let ready = Instant::now();
    let cpu_start = cpu();
    for (index, row) in rows.iter().enumerate() {
        let values = sim
            .event_slots(&row.inputs)
            .map_err(|e| format!("event {} {e:?}", index + 1))?;
        trace.extend_from_slice(values);
    }
    let cost = cpu() - cpu_start;
    let stop = Instant::now();
    if width == 0 || trace.len() != count {
        return Err("trace length".into());
    }
    for (index, (row, actual)) in rows.iter().zip(trace.chunks_exact(width)).enumerate() {
        if row.expect.len() != width || row.before.is_some() {
            return Err("expected output width".into());
        }
        for (&pin, sample) in names.iter().zip(actual) {
            let expected = row.expect.get(pin).ok_or("missing expected output")?;
            let value = sample
                .as_ref()
                .ok_or_else(|| format!("event {} {pin} unknown", index + 1))?;
            if value != expected {
                return Err(format!(
                    "event {} {pin} expected={expected} actual={value}",
                    index + 1
                ));
            }
        }
    }
    let checked = Instant::now();
    println!(
        "{}",
        json!({
            "events":rows.len(), "outputs":names, "checked":count, "rss":peak(),
            "read":(loaded-start).as_nanos(), "build":(built-loaded).as_nanos(),
            "plan":(planned-built).as_nanos(), "decode":(decoded-planned).as_nanos(),
            "init":(ready-decoded).as_nanos(), "kernel":(stop-ready).as_nanos(),
            "thread":cost, "validate":(checked-stop).as_nanos()
        })
    );
    Ok(())
}
