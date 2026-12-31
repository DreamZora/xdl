//! In-memory edits of the 7d workloads must invalidate exactly the affected plans.
#[path = "fixtures/mac.rs"]
mod mac;

use std::{collections::BTreeMap, fs, ptr};
use xumi::{
    project::{Build, Project},
    sim::{Sample, Values},
};

const FIFO: &str = "examples/fifo2/next.xum";
const UART: &str = "examples/uart/UartTx.xum";

// First file is the top. Last file is the edited leaf (both for Alu32).
fn replay_edit<const N: usize>(
    files: &[&str],
    edit: (&str, &str),
    invalidated: &[&str],
    ports: [&str; N],
    inputs: &[[u32; N]],
) -> (Vec<Sample>, Vec<Sample>) {
    let mut sources: BTreeMap<String, String> = files
        .iter()
        .map(|&path| (path.into(), fs::read_to_string(path).unwrap()))
        .collect();
    let mut project = Project::default();
    let params = Default::default();
    let old = project.build(&sources, files[0], &params).unwrap();
    for symbol in &old.order {
        old.specialization_plan(symbol)
            .unwrap()
            .interpreter()
            .unwrap();
    }
    let unchanged = project.build(&sources, files[0], &params).unwrap();
    let leaf = sources.get_mut(*files.last().unwrap()).unwrap();
    assert_eq!(leaf.matches(edit.0).count(), 1);
    *leaf = leaf.replace(edit.0, edit.1);
    let warm = project.build(&sources, files[0], &params).unwrap();
    let cold = Project::default()
        .build(&sources, files[0], &params)
        .unwrap();
    for (symbol, def) in &old.definitions {
        let plan = old.specialization_plan(symbol).unwrap();
        assert!(
            ptr::eq(plan, unchanged.specialization_plan(symbol).unwrap()),
            "{symbol}"
        );
        assert_eq!(
            ptr::eq(plan, warm.specialization_plan(symbol).unwrap()),
            !invalidated.contains(&def.design.module.as_str()),
            "{symbol}"
        );
    }
    let run = |build: &Build| {
        let mut sim = build.simulation_plan().unwrap().interpreter().unwrap();
        inputs
            .iter()
            .map(|&row| {
                let pins: Values = ports
                    .into_iter()
                    .zip(row)
                    .map(|(port, value)| (port.into(), value.into()))
                    .collect();
                sim.step(&pins).unwrap()
            })
            .collect::<Vec<_>>()
    };
    let updated = run(&warm);
    assert_eq!(updated, run(&cold));
    (run(&unchanged), updated)
}

#[test]
fn rig_counter_edit_invalidates_both_widths_and_paths() {
    let (old, new) = replay_edit(
        &[
            "experiments/hierarchy_probe/rig/Rig.xum",
            "experiments/hierarchy_probe/rig/lanes/Dual.xum",
            "experiments/hierarchy_probe/rig/lanes/Sender.xum",
            "experiments/hierarchy_probe/rig/monitor/Monitor.xum",
            "examples/edge_detect/next.xum",
            FIFO,
            UART,
            "examples/counter/next.xum",
        ],
        ("count +% 1", "count +% 2"),
        &["Rig", "Dual", "Sender", "Monitor", "Counter"],
        ["rst", "a", "b", "c", "d"],
        &[[1, 0, 0, 0, 0], [0, 1, 0, 0, 0], [0; 5], [0; 5], [0; 5]],
    );
    assert_eq!(old[4].after["n"], 1u32.into());
    assert_eq!(new[4].after["n"], 2u32.into());
}

#[test]
fn pipe_release_reaches_the_input_before_the_edge() {
    let (old, new) = replay_edit(
        &["experiments/hierarchy_probe/Pipe.xum", FIFO],
        ("!full | ready_out", "!full"),
        &["Pipe", "Fifo2"],
        ["rst", "valid_in", "data_in", "ready_out"],
        &[
            [1, 0, 0, 0],
            [0, 1, 0, 0],
            [0, 1, 1, 0],
            [0, 1, 2, 0],
            [0, 1, 3, 0],
            [0, 1, 4, 1],
        ],
    );
    assert_eq!(old[4].after["ready_in"], 0u32.into());
    assert_eq!(old[5].before.as_ref().unwrap()["ready_in"], 1u32.into());
    assert_eq!(new[5].before.as_ref().unwrap()["ready_in"], 0u32.into());
}

#[test]
fn round_robin_grant_reset_changes_first_winner() {
    let (old, new) = replay_edit(
        &[
            "examples/round_robin/RoundRobinTx.xum",
            FIFO,
            UART,
            "examples/round_robin/Grant.xum",
        ],
        ("prefer_b: bit = 0", "prefer_b: bit = 1"),
        &["RoundRobinTx", "Grant"],
        ["rst", "valid_a", "data_a", "valid_b", "data_b"],
        &[[1, 0, 0, 0, 0], [0, 1, 23, 1, 34]],
    );
    assert_eq!(old[1].after["payload"], 23u32.into());
    assert_eq!(new[1].after["payload"], 34u32.into());
}

#[test]
fn alu_operator_edit_changes_combinational_result() {
    let alu = if cfg!(feature = "word-ops") {
        "examples/rv32/Alu32.xum"
    } else {
        "tests/fixtures/Alu32.xum"
    };
    let (old, new) = replay_edit(
        &[alu],
        ("a +% b", "a -% b"),
        &["Alu32"],
        ["a", "b", "op"],
        &[[9, 4, 0]],
    );
    assert_eq!(old[0].after["y"], 13u32.into());
    assert_eq!(new[0].after["y"], 5u32.into());
}

#[test]
fn mac_product_edit_reaches_both_pipeline_stages() {
    let (old, new) = replay_edit(
        &["examples/mac/Mac2.xum", mac::STAGE, mac::PRODUCT],
        if cfg!(feature = "full-product") {
            ("smul(a, b)", "smul(a, b +% (b & 1))")
        } else {
            ("? x0 : 0", "? x1 : 0")
        },
        &["Mac2", "Mac1", "Mul8"],
        ["rst", "load0", "load1", "w0", "w1", "act", "psum"],
        &[
            [1, 0, 0, 0, 0, 0, 0],
            [0, 1, 1, 1, 3, 0, 0],
            [0, 0, 0, 0, 0, 5, 7],
            [0, 0, 0, 0, 0, 255, 0],
            [0; 7],
        ],
    );
    // The edit doubles the partial product for bit zero of each weight.
    assert_eq!(old[3].after["sum1"], (7u32 + 5 + 15).into());
    assert_eq!(new[3].after["sum1"], (7u32 + 10 + 20).into());
    // Activation 0xff is -1, sign extended before both accumulations.
    assert_eq!(old[4].after["sum1"], (-4i32 as u32).into());
    assert_eq!(new[4].after["sum1"], (-6i32 as u32).into());
}
