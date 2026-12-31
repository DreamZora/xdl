#![cfg(feature = "llvm-orc")]
//! Check the flattened project kernel and the separately invoked specializations.

#[path = "../examples/orc_edits/scenario.rs"]
mod scenario;

use scenario::{edits, inputs, pins, Edit};
use std::{ptr, sync::Arc};
use xumi::{
    project::{Build, Project},
    sim::{OrcTrace, Values},
};

fn replay(build: &Build, edit: &Edit, rows: &[Values]) -> OrcTrace {
    let plan = build.simulation_plan().unwrap();
    let mut sim = plan.orc().unwrap();
    assert!(plan.has_orc());
    let batch = sim.prepare(rows).unwrap();
    let trace = sim.replay(&batch).unwrap();
    edit.check(&trace);
    trace
}

fn check_plans(build: &Build, previous: Option<&Build>) {
    for (i, symbol) in build.order.iter().enumerate() {
        let plan = build.specialization_plan(symbol).unwrap();
        let hit = build.reused.contains(symbol);
        assert_eq!(plan.has_orc(), hit, "{symbol}");
        if let Some(old) = previous {
            // The same module can acquire a new symbol on a width edit.
            let old_plan = old.specialization_plan(&old.order[i]).unwrap();
            assert_eq!(ptr::eq(plan, old_plan), hit, "{symbol}");
        }
    }
}

fn run_children(build: &Build, trace: &OrcTrace) {
    // Compiling Bank expands both lanes but must not populate any standalone
    // specialization's cache. Verify each before explicitly invoking it.
    for symbol in &build.order {
        if symbol == &build.top {
            continue;
        }
        let plan = build.specialization_plan(symbol).unwrap();
        assert_eq!(plan.has_orc(), build.reused.contains(symbol), "{symbol}");
        let mut sim = plan.orc().unwrap();
        assert!(plan.has_orc());
        // Sample 1 runs the left lane immediately after reset. Compare each
        // standalone invocation with this independently checked observation.
        let (key, actual, expected) = match plan.design().module.as_str() {
            "Lane" => {
                let row = |rst| pins([("rst", rst), ("run", 1)]);
                assert!(sim.step(&row(1)).unwrap().before.is_none());
                let mut fresh = plan.orc().unwrap();
                assert_eq!(fresh.step(&row(0)).unwrap_err().code, "E_UNINITIALIZED");
                ("data", sim.step(&row(0)).unwrap(), trace.after(1)[0])
            }
            "Counter" => {
                let row = |rst| pins([("rst", rst), ("clear", 0), ("enable", 1)]);
                assert!(sim.step(&row(1)).unwrap().before.is_none());
                ("value", sim.step(&row(0)).unwrap(), trace.after(1)[0])
            }
            "Other" => ("y", sim.step(&pins([("x", 1)])).unwrap(), trace.after(1)[2]),
            _ => unreachable!(),
        };
        assert_eq!(actual.after[key], expected.into(), "{symbol}");
    }
}

#[test]
fn incremental_kernels_and_clean_builds_follow_the_same_edit_stream() {
    let rows = inputs();
    let mut project = Project::default();
    let mut previous: Option<(Edit, Build)> = None;
    // One project for 162 requests, including 107 successful changes after
    // excluding the first build and 18 unchanged, error and repair triples.
    // Each return to the starting sources reverses all three hardware edits.
    for edit in (0..18).flat_map(|_| edits()) {
        let warm = edit.build(&mut project);
        let cold = edit.build(&mut Project::default());
        edit.compare(&warm, &cold);
        let Ok(build) = warm else {
            // Repair must still find the last *successful* snapshot.
            continue;
        };
        let clean = cold.unwrap();
        for target in ["v", "sv"] {
            assert_eq!(
                build.rtl(target, true, false).unwrap(),
                clean.rtl(target, true, false).unwrap()
            );
        }
        check_plans(&clean, None);
        check_plans(&build, previous.as_ref().map(|(_, b)| b));
        let trace = replay(&build, &edit, &rows);
        replay(&clean, &edit, &rows);
        run_children(&build, &trace);

        if let Some((prior, old)) = &previous {
            assert_eq!(
                Arc::ptr_eq(&build.timing, &old.timing),
                !build.timing_rebound
            );
            match edit.name {
                "comment" => {
                    assert_ne!(
                        build.rtl("v", true, false).unwrap(),
                        old.rtl("v", true, false).unwrap()
                    );
                    assert_eq!(
                        build.rtl("v", false, false).unwrap(),
                        old.rtl("v", false, false).unwrap()
                    );
                }
                "timing" => assert_ne!(build.timing_json(), old.timing_json()),
                // A live old snapshot must keep its original stride even now.
                "leaf" => {
                    replay(old, prior, &rows);
                }
                _ => (),
            }
        }
        previous = Some((edit, build));
    }
}
