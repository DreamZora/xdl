use super::*;
use crate::commands::trace::{Graph, Options};
use std::io::{self, BufRead};
use xumi::sim::{ClockAction, SamplingClock};

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Row {
    inputs: Pins,
}

pub(super) fn read(file: &str) -> Result<Vec<Values>> {
    let input: Box<dyn BufRead> = if file == "-" {
        Box::new(io::stdin().lock())
    } else {
        Box::new(io::BufReader::new(
            std::fs::File::open(file).map_err(|e| format!("{file}: {e}"))?,
        ))
    };
    let mut rows = vec![];
    for (i, line) in input.lines().enumerate() {
        let line = line.map_err(|e| format!("{file}:{}: {e}", i + 1))?;
        if !line.trim_start().starts_with('{') {
            return Err(format!(
                "{file}:{}: E_VECTOR: expected a JSON object",
                i + 1
            ));
        }
        let row = serde_json::from_str::<Row>(&line)
            .map_err(|e| format!("{file}:{}: E_VECTOR: {e}", i + 1))?;
        rows.push(row.inputs.0);
    }
    if rows.is_empty() {
        return Err("expected at least one sample".into());
    }
    Ok(rows)
}

fn reset(domain: &Domain, inputs: &Values) -> bool {
    domain
        .reset
        .as_ref()
        .is_some_and(|pin| inputs[pin].is_one() == domain.active_high)
}

fn known(values: Values) -> Observed {
    values.into_iter().map(|(k, v)| (k, Some(v))).collect()
}

pub(super) fn check(
    files: &Files,
    build: &Build,
    check: &Check,
    issue: &Domain,
    receipt: &Domain,
    rows: &[Values],
) -> Result<Value> {
    let observed;
    let build = if check.probes.is_empty() {
        build
    } else {
        observed = build.with_array_views();
        &observed
    };
    let mut capture = probe::Capture::new(files, build, check)?;
    let diagnostic = |e| files.diagnostic(e);
    let observed;
    let plan = if capture.paths.is_empty() {
        build.simulation_plan().map_err(diagnostic)?
    } else {
        observed = build
            .probed_simulation_plan(&capture.paths)
            .map_err(diagnostic)?;
        &observed
    };
    let mut monitor = rules::Monitor::default();
    let orc = matches!(check.mode, Mode::Samples { orc: true, .. });
    let engine = if orc { "orc" } else { "interpreter" };
    let events = matches!(check.mode, Mode::Events { .. });
    let mut accepted_edges = 0usize;
    let mut delivery_edges = 0usize;
    if events {
        let mut sim = plan.event_interpreter().map_err(diagnostic)?;
        let mut issue_clock = SamplingClock::default();
        let mut receipt_clock = SamplingClock::default();
        for (i, inputs) in rows.iter().enumerate() {
            let index = i + 1;
            let (before, after) = sim
                .event_phases(inputs)
                .map_err(|e| format!("event {index}: {}", diagnostic(e)))?;
            capture.record(index, inputs, Some(&before), &after)?;
            // An assertion clears outstanding traffic even when clocks
            // stop. A local release edge is not a new cancellation on the
            // other side, which may already have restarted.
            let left = issue_clock.advance(issue, inputs).map_err(diagnostic)?;
            let right = receipt_clock.advance(receipt, inputs).map_err(diagnostic)?;
            let send = left == ClockAction::Capture;
            let receive = right == ClockAction::Capture;
            let clear = (left == ClockAction::Reset && reset(issue, inputs))
                || (right == ClockAction::Reset && reset(receipt, inputs));
            accepted_edges += usize::from(send);
            delivery_edges += usize::from(receive);
            monitor.sample(
                check,
                rules::Sample {
                    index,
                    inputs,
                    before: &before,
                    issue: send,
                    receipt: receive,
                    reset: clear,
                },
            );
        }
    } else {
        let mut run =
            |step: &mut dyn FnMut(&Values) -> xumi::Result<xumi::sim::Sample>| -> Result<()> {
                for (i, inputs) in rows.iter().enumerate() {
                    let index = i + 1;
                    let result =
                        step(inputs).map_err(|e| format!("sample {index}: {}", diagnostic(e)))?;
                    let before = result.before.map(known);
                    if !capture.paths.is_empty() {
                        capture.record(index, inputs, before.as_ref(), &known(result.after))?;
                    }
                    let Some(before) = before else { continue };
                    monitor.sample(
                        check,
                        rules::Sample {
                            index,
                            inputs,
                            before: &before,
                            issue: true,
                            receipt: true,
                            reset: reset(issue, inputs),
                        },
                    );
                }
                Ok(())
            };
        if orc {
            #[cfg(feature = "llvm-orc")]
            {
                let mut sim = plan.orc().map_err(diagnostic)?;
                run(&mut |row| sim.step(row))?;
            }
            #[cfg(not(feature = "llvm-orc"))]
            return Err("E_TARGET: ORC requires a build with --features llvm-orc".into());
        } else {
            let mut sim = plan.interpreter().map_err(diagnostic)?;
            run(&mut |row| sim.step(row))?;
        }
    }
    let mut report = monitor.verdict(check);
    report["engine"] = json!(engine);
    if events {
        report["events"] = json!(rows.len());
        report["issue_edges"] = json!(accepted_edges);
        report["delivery_edges"] = json!(delivery_edges);
    }
    if !capture.paths.is_empty() {
        report["probes"] = capture.finish(files, build, check, engine)?;
    }
    let first = &report["first"];
    if let Some(n) = first["sample"].as_u64() {
        let n = n as usize;
        let signal = first["signal"].as_str().unwrap();
        let inputs = rows[..n].iter().map(values).collect::<Vec<_>>();
        let timeline = events.then(|| {
            inputs
                .iter()
                .map(|row| json!({"inputs":row}))
                .collect::<Vec<_>>()
        });
        let graph = Graph::new(&build.dump(), None, timeline.as_deref())?;
        let words = first["expected"].is_number() && first["actual"].is_number();
        report["trace"] = graph.trace(
            signal,
            n,
            "before",
            Options {
                expected: words.then_some(&first["expected"]),
                actual: words.then_some(&first["actual"]),
                ..Options::default()
            },
        )?;
        if !matches!(check.mode, Mode::Formal { .. }) {
            report["inputs"] = Value::Array(inputs);
        }
    }
    Ok(report)
}
