//! Benchmark already-decoded event vectors, retaining every output for checking.
//! Fixtures use unsigned JSON integers up to 64 bits, or null for unknown pins.
use num_traits::ToPrimitive;
use serde_json::json;
use std::{collections::BTreeMap, fs, time::Instant};
use xumi::{project::Project, sim::Values};

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Row {
    inputs: BTreeMap<String, u64>,
    expect: BTreeMap<String, Option<u64>>,
}

fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [engine, stimulus, top, libs @ ..] = args.as_slice() else {
        return Err("usage: orc_events interpreter|orc vectors top.xum [lib.xum ...]".into());
    };
    let native = match engine.as_str() {
        "interpreter" => false,
        "orc" => true,
        _ => return Err("unknown engine".into()),
    };
    let read = |p: &str| fs::read_to_string(p).map_err(|e| format!("{p}: {e}"));
    let mut files = BTreeMap::new();
    for path in std::iter::once(top).chain(libs) {
        files.insert(path.clone(), read(path)?);
    }
    let build = Project::default()
        .build(&files, top, &Values::new())
        .map_err(|e| format!("{e:?}"))?;
    let plan = build.simulation_plan().map_err(|e| format!("{e:?}"))?;
    let mut inputs = vec![];
    let mut expected = vec![];
    for line in read(stimulus)?.lines() {
        let row: Row = serde_json::from_str(line).map_err(|e| e.to_string())?;
        inputs.push(
            row.inputs
                .into_iter()
                .map(|(k, v)| (k, v.into()))
                .collect::<Values>(),
        );
        expected.push(row.expect);
    }
    if expected.is_empty() {
        return Err("no events".into());
    }

    let mut report = json!({"engine":engine, "events":inputs.len()});
    for phase in ["first", "hot"] {
        let reused = if native {
            plan.has_orc_events()
        } else {
            plan.has_program(true)
        };
        assert_eq!(reused, phase == "hot");
        let init = Instant::now();
        let mut sim = if native {
            plan.orc_events()
        } else {
            plan.event_interpreter()
        }
        .map_err(|e| format!("{e:?}"))?;
        let init_ns = init.elapsed().as_nanos();
        assert_eq!(sim.engine(), engine);
        let ports: Vec<_> = sim.outputs().map(|p| p.name.as_str()).collect();
        let mut output = Vec::with_capacity(ports.len() * inputs.len());
        let begin = Instant::now();
        for row in &inputs {
            let slots = sim.event_slots(row).map_err(|e| format!("{e:?}"))?;
            output.extend(
                slots
                    .iter()
                    .map(|s| s.as_ref().map(|v| v.to_u64().expect("fixture exceeds u64"))),
            );
        }
        let replay_ns = begin.elapsed().as_nanos();
        for (i, pins) in output.chunks_exact(ports.len()).enumerate() {
            assert_eq!(expected[i].len(), ports.len());
            for (name, value) in ports.iter().zip(pins) {
                assert_eq!(*value, expected[i][*name], "event {} {name}", i + 1);
            }
        }
        report[phase] = json!({"init_ns":init_ns,"replay_ns":replay_ns});
    }
    println!("{report}");
    Ok(())
}
