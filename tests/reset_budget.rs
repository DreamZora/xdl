#![cfg(feature = "reset-budgets")]
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::{compile_with_timing, dump, project::Project};

const COUNTER: &str = include_str!("../examples/counter/next.xum");
const RESET: &str = "reset rst relative rising(clk) min -1ps max 200ps";

fn board(top: &str, clause: &str) -> String {
    format!("timing for {top} {{\n {clause}\n clock clk = 10ns\n}}")
}

fn report(src: &str, file: &str) -> xumi::Result<Value> {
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
    let src = include_str!("../examples/clocks/level.xum").replace("async_sync", "sync");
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
    let unused = include_str!("../experiments/stage63scope/Unused.xum");
    for target in ["wipe", "spare"] {
        let err = report(unused, &board("Unused", &RESET.replace("rst", target))).unwrap_err();
        assert_eq!(err.code, "E_TIMING_TARGET");
        assert_eq!(err.source.as_deref(), Some("board"));
        assert_eq!(err.at.line, 2);
    }
}

#[test]
fn memory_control_is_not_array_initialization() {
    let ram = include_str!("../examples/storage/ram.xum");
    let t = report(ram, &board("Ram", RESET)).unwrap();
    let row = &t["io_budgets"][0];
    assert_eq!(row["register_bits"], 0);
    assert_eq!(row["clocked_memories"], 1);
}

#[test]
fn propagate_through_aliases_and_recount_shared_children_after_edits() {
    let src = include_str!("../examples/hierarchy/Pair.xum")
        .replace("2 * W", "W")
        .replace("in rst:", "in flush:")
        .replace("high(rst)", "high(flush)")
        .replace("= rst", "= flush");
    let mut sources = BTreeMap::from([
        ("pair".into(), src.clone()),
        (
            "child".into(),
            include_str!("../examples/hierarchy/Lane.xum").into(),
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
            src.replace("pos = 8", &format!("pos = {width}")),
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

#[test]
fn oversized_loads_fail_at_the_budget_without_hiding_other_pins() {
    let width = 1usize << (usize::BITS - 1);
    let src = format!(
        "module Huge(in clk: clock, in rst: reset, in slow: clock,
        in other: reset, out alive: bit @core, out visible: bit @aux) {{
        domain core = rising(clk) reset sync high(rst)
        domain aux = rising(slow) reset sync low(other)
        sync core {{
            reg a: uint[{width}] = 0
            reg b: uint[{width}] = 0
            next a = a
            next b = b
            drive alive = 1
        }}
        sync aux {{
            reg bit0: bit = 0
            next bit0 = !bit0
            drive visible = bit0
        }}
    }}"
    );
    let error = report(&src, &board("Huge", RESET)).unwrap_err();
    assert_eq!(
        (error.code, error.source.as_deref(), error.at.line),
        ("E_LIMIT", Some("board"), 2)
    );
    assert!(error.message.contains("Huge.rst"));
    let other =
        "timing for Huge { clock slow=15ns reset other relative rising(slow) min 0ns max 2ns }";
    assert_eq!(
        report(&src, other).unwrap()["io_budgets"][0]["register_bits"],
        1
    );
}

#[test]
fn repeated_children_cannot_wrap_the_parent_load_count() {
    let width = 1usize << (usize::BITS - 1);
    let child = format!(
        "module Wide(in clk: clock, in rst: reset, out q: bit) {{
        sync rising(clk) reset high(rst) {{
            reg held: uint[{width}] = 0
            next held = held
            drive q = 1
        }}
    }}"
    );
    let src = "module Double(in clk: clock, in rst: reset, out q: bit) {
        sync rising(clk) reset high(rst) {
            inst lhs = Wide(clk = clk, rst = rst)
            inst rhs = Wide(clk = clk, rst = rst)
            drive q = lhs.q & rhs.q
        }
    }";
    let files = BTreeMap::from([("top".into(), src.into()), ("wide".into(), child)]);
    let mut project = Project::default();
    let error = project
        .build_with_timing(
            &files,
            "top",
            &Default::default(),
            &[("load.xumt", &board("Double", RESET))],
        )
        .unwrap_err();
    assert_eq!(error.code, "E_LIMIT");
    assert_eq!(error.source.as_deref(), Some("load.xumt"));
    assert!(error.message.contains("Double.rst"));
}
