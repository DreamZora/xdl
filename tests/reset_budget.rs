#![cfg(feature = "experimental-reset-budgets")]
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xdl::{compile_with_timing, dump, project::Project};

const COUNTER: &str = include_str!("../examples/counter/next.xdl");
const RESET: &str = "reset rst relative rising(clk) min -1ps max 200ps";

fn board(top: &str, clause: &str) -> String {
    format!("timing for {top} {{\n {clause}\n clock clk = 10ns\n}}")
}

fn report(src: &str, file: &str) -> xdl::Result<Value> {
    Ok(compile_with_timing("top", src, &Default::default(), &[("board", file)])?.timing_json())
}

#[test]
fn signed_window_merges_origins_and_preserves_hardware() {
    let src = COUNTER.replace(
        "sync rising",
        &format!("timing {{ clock clk=10ns {RESET} }} sync rising"),
    );
    let board = board("Counter", &RESET.replace("-1ps", "-1000fs"));
    let first = compile_with_timing("top", &src, &Default::default(), &[]).unwrap();
    let both = compile_with_timing("top", &src, &Default::default(), &[("board", &board)]).unwrap();
    assert_eq!(dump(&first.design), dump(&both.design));
    let report = both.timing_json();
    let budget = &report["io_budgets"][0];
    assert_eq!(budget["reset"], true);
    assert_eq!(budget["active_high"], true);
    assert_eq!(budget["register_bits"], 4);
    assert_eq!(budget["clocked_memories"], 0);
    assert_eq!(budget["direction"], "input");
    assert_eq!(budget["min_ns"], "-1/1000");
    assert_eq!(budget["max_ns"], "1/5");
    assert_eq!(budget["sources"][0]["file"], "top");
    assert_eq!(budget["sources"][1]["file"], "board");
    assert_eq!(
        report["unconstrained_io"],
        json!(["clear", "enable", "value"])
    );
    assert_eq!(report["sta"], "not_run");
    let error = self::report(&src, &board.replace("200ps", "210ps")).unwrap_err();
    assert_eq!(error.code, "E_TIMING_CONFLICT");
    assert_eq!(error.source.as_deref(), Some("board"));
    assert_eq!(error.context.unwrap().secondary.unwrap().0, "top");
}

#[test]
fn require_the_actual_clock_and_edge_independent_of_polarity() {
    let src = include_str!("../examples/clocks/level.xdl").replace("async_sync", "sync");
    let file = "timing for LevelBridge { clock clk_src=10ns clock clk_dst=10ns
        reset rst_dst_n relative falling(clk_dst) min 0ns max 2ns }";
    let result = report(&src, file).unwrap();
    let row = &result["io_budgets"][0];
    assert_eq!(row["active_high"], false);
    assert_eq!(row["register_bits"], 2);
    assert_eq!(row["edge"], "falling");
    for reference in ["rising(clk_dst)", "falling(clk_src)"] {
        let error = report(&src, &file.replace("falling(clk_dst)", reference)).unwrap_err();
        assert_eq!(error.code, "E_TIMING_TARGET");
        assert!(error.message.contains("falling(clk_dst)"));
        assert_eq!(error.context.unwrap().secondary.unwrap().0, "top");
    }
    for mode in ["async", "async_sync"] {
        let e = report(
            &src.replace("reset sync low", &format!("reset {mode} low")),
            file,
        )
        .unwrap_err();
        assert!(e.message.contains("recovery/removal"));
    }
}

#[test]
fn reject_an_unused_or_misclassified_endpoint_and_two_active_edges() {
    for clause in [
        "reset clear",
        "reset clk",
        "reset value",
        "input rst",
        "output rst",
    ] {
        let file = board("Counter", &RESET.replace("reset rst", clause));
        assert_eq!(report(COUNTER, &file).unwrap_err().code, "E_TIMING_TARGET");
    }
    let file = board("Counter", RESET);
    let err = report(&COUNTER.replace("rising(clk)", "both(clk)"), &file).unwrap_err();
    assert!(err.message.contains("single active"), "{err:?}");
    let unused = include_str!("../experiments/stage63scope/Unused.xdl");
    for target in ["wipe", "spare"] {
        let err = report(unused, &board("Unused", &RESET.replace("rst", target))).unwrap_err();
        assert_eq!(err.code, "E_TIMING_TARGET");
        assert_eq!(err.source.as_deref(), Some("board"));
        assert_eq!(err.at.line, 2);
    }
}

#[test]
fn memory_control_is_not_array_initialization() {
    let ram = include_str!("../examples/storage/ram.xdl");
    let t = report(ram, &board("Ram", RESET)).unwrap();
    let row = &t["io_budgets"][0];
    assert_eq!(row["register_bits"], 0);
    assert_eq!(row["clocked_memories"], 1);
}

#[test]
fn propagate_through_aliases_and_recount_shared_children_after_edits() {
    let src = include_str!("../examples/hierarchy/Pair.xdl")
        .replace("2 * W", "W")
        .replace("in rst:", "in flush:")
        .replace("high(rst)", "high(flush)")
        .replace("= rst", "= flush");
    let mut sources = BTreeMap::from([
        ("pair".into(), src),
        (
            "child".into(),
            include_str!("../examples/hierarchy/Lane.xdl").into(),
        ),
        ("leaf".into(), COUNTER.into()),
    ]);
    let file = board("Pair", &RESET.replace("rst", "flush"));
    let mut project = Project::default();
    let check = |p: &mut Project, s: &BTreeMap<String, String>, f: &str| {
        p.build_with_timing(s, "pair", &Default::default(), &[("file", f)])
    };
    for width in [8, 4, 8] {
        sources.insert(
            "pair".into(),
            sources["pair"]
                .replace("pos = 8", "pos = 4")
                .replace("pos = 4", &format!("pos = {width}")),
        );
        let cold = check(&mut Project::default(), &sources, &file).unwrap();
        let warm = check(&mut project, &sources, &file).unwrap();
        assert_eq!(warm.timing_json(), cold.timing_json());
        assert_eq!(
            warm.timing_json()["io_budgets"][0]["register_bits"],
            2 * width
        );
        assert!(check(&mut project, &sources, &file.replace("rising", "falling")).is_err());
        assert!(!check(&mut project, &sources, &file).unwrap().timing_rebound);
        let edited = check(&mut project, &sources, &file.replace("200ps", "300ps")).unwrap();
        assert!(edited.rebuilt.is_empty() && edited.timing_rebound);
    }
}
