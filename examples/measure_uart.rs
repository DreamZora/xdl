//! In-memory edit to a checked frame boundary or the first mismatching stop tick.
//! Sources and stimuli are prepared outside the timer. The model stage includes
//! flattening and interpreter creation. Replay includes both edge observations.
#[path = "uart/bench.rs"]
mod bench;

use bench::Snapshot;
use std::{fmt::Write, time::Instant};
use xumi::{
    project::{Build, Project},
    sim::{Interpreter, Sample, Values},
};

struct Run {
    build: Build,
    build_ns: u128,
    model_ns: u128,
    replay_ns: u128,
    total_ns: u128,
    mismatch: Option<usize>,
}

fn timed(project: &mut Project, input: &Snapshot, vectors: &[(Values, Sample)]) -> Run {
    let start = Instant::now();
    let build = input.build(project);
    let built = Instant::now();
    let model = build.simulation_design().unwrap();
    let mut sim = Interpreter::new(&model).unwrap();
    let ready = Instant::now();
    let mut mismatch = None;
    for (i, (pins, expected)) in vectors.iter().enumerate() {
        let actual = sim.step(pins).unwrap();
        if actual != *expected {
            // Only an early falling edge is the seeded fault.
            assert_eq!(actual.before, expected.before);
            assert_eq!(actual.after["ready_in"], expected.after["ready_in"]);
            assert_eq!(expected.after["tx"], 1u8.into());
            assert_eq!(actual.after["tx"], 0u8.into());
            mismatch = Some(i + 1);
            break;
        }
    }
    let end = Instant::now();
    Run {
        build,
        build_ns: (built - start).as_nanos(),
        model_ns: (ready - built).as_nanos(),
        replay_ns: (end - ready).as_nanos(),
        total_ns: (end - start).as_nanos(),
        mismatch,
    }
}

fn measure(rounds: usize) -> String {
    let mut csv = String::from(concat!(
        "edit,div,round,first,outcome,sample,cold_build_ns,warm_build_ns,",
        "cold_model_ns,warm_model_ns,cold_replay_ns,warm_replay_ns,",
        "cold_total_ns,warm_total_ns,cold_rebuilt,warm_rebuilt\n"
    ));
    let inputs = bench::snapshots();
    for (i, input) in inputs.iter().enumerate() {
        let div = input.div;
        let boundary = 3 + 10 * div;
        // Always compare with a full stop bit, even in the faulty design.
        let vectors = bench::vectors(div, false);
        let probe = |p: &mut Project| timed(p, input, &vectors[..boundary]);
        let fault = (input.name == "fault").then_some(boundary - 1);
        for round in 1..=rounds {
            let mut project = Project::default();
            // The initial snapshot has no predecessor: both starts are empty.
            let previous = i.checked_sub(1).map(|j| inputs[j].build(&mut project));
            let mut fresh = Project::default();
            let (first, cold, warm) = if (round + i) % 2 == 0 {
                ("cold", probe(&mut fresh), probe(&mut project))
            } else {
                let warm = probe(&mut project);
                ("warm", probe(&mut fresh), warm)
            };
            assert_eq!(cold.mismatch, fault, "cold {}", input.name);
            assert_eq!(warm.mismatch, fault, "warm {}", input.name);
            input.check_reuse(None, &cold.build);
            input.check_reuse(previous.as_ref(), &warm.build);
            let (outcome, sample) = match warm.mismatch {
                Some(sample) => ("stop_error", sample),
                None => ("frame", boundary),
            };
            writeln!(
                csv,
                "{},{div},{round},{first},{outcome},{},{},{},{},{},{},{},{},{},{},{}",
                input.name,
                sample,
                cold.build_ns,
                warm.build_ns,
                cold.model_ns,
                warm.model_ns,
                cold.replay_ns,
                warm.replay_ns,
                cold.total_ns,
                warm.total_ns,
                cold.build.rebuilt.len(),
                warm.build.rebuilt.len()
            )
            .unwrap();
        }
    }
    csv
}

fn main() {
    print!("{}", measure(101));
}

#[test]
fn shortening_stop_must_fail_before_the_frame_boundary_in_both_orders() {
    let csv = measure(2);
    let lines = csv.lines().skip(1).collect::<Vec<_>>();
    assert_eq!(lines.len(), 12);
    assert!(lines[8].starts_with("fault,8,1,warm,stop_error,82,"));
    assert!(lines[9].starts_with("fault,8,2,cold,stop_error,82,"));
    assert!(lines[10].starts_with("repair,8,1,cold,frame,83,"));
}
