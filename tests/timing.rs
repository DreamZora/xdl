use serde_json::json;
use std::collections::BTreeMap;
use xumi::{compile, compile_with_timing, dump, Compilation};

const BLINK: &str = include_str!("../examples/blink/next.xum");
const TIMED: &str = include_str!("../examples/timing/Blink.xum");
const BOARD: &str = include_str!("../examples/timing/board50.xumt");
const FAST: &str = include_str!("../examples/timing/board100.xumt");

fn check(src: &str, files: &[(&str, &str)]) -> xumi::Result<Compilation> {
    compile_with_timing("top.xum", src, &BTreeMap::new(), files)
}

#[test]
fn merge_by_input_with_independent_hardware_and_locations() {
    let c = check(TIMED, &[("board.xumt", BOARD)]).unwrap();
    let report = c.timing_json();
    assert_eq!(report["level"], "L0");
    assert_eq!(report["sta"], "not_run");
    assert_eq!(report["unconstrained_io"], json!(["rst", "led"]));
    assert_eq!(c.timing.clocks.len(), 1);
    let clock = &report["clocks"][0];
    assert_eq!(clock["period_ns"], "20");
    assert_eq!(clock["rise_ns"], "0");
    assert_eq!(clock["fall_ns"], "10");
    assert_eq!(clock["default_waveform"], true);
    assert_eq!(clock["sources"].as_array().unwrap().len(), 3);
    assert_eq!(clock["declared_at"]["line"], 2);
    assert_eq!(report["requirements"][0]["expected_hz"], "50000000");
    let plain = check(BLINK, &[]).unwrap();
    let board = check(BLINK, &[("board.xumt", BOARD)]).unwrap();
    assert_eq!(plain.timing_json()["unconstrained_clocks"], json!(["clk"]));
    assert_eq!(dump(&plain.design), dump(&board.design));
    assert_eq!(
        board.timing_json()["clocks"][0]["sources"][0]["file"],
        "board.xumt"
    );
}

#[test]
fn all_units_are_exact_even_beyond_machine_precision() {
    for value in [
        "20_000_000fs",
        "20000ps",
        "20ns",
        "0.02us",
        "0.00002ms",
        "50_000_000Hz",
        "50000kHz",
        "50.00MHz",
        "0.05GHz",
    ] {
        let board = BOARD.replace("50MHz", value);
        let c = check(TIMED, &[("u.xumt", &board)]).unwrap();
        assert_eq!(c.timing_json()["clocks"][0]["period_ns"], "20");
    }
    let text = TIMED.replace("20ns", "20.0000000000000000001ns");
    let error = compile("top.xum", &text, &BTreeMap::new()).unwrap_err();
    assert_eq!(error.code, "E_TIMING_CONFLICT");
    assert!(error
        .message
        .contains("200000000000000000001/10000000000000000000ns"));
}

#[test]
fn waveform_equality_and_conflict_are_independent_of_file_order() {
    let custom = (
        "a.xumt",
        "timing for Blink {clock clk = period(20ns,rise=0ns,fall=10ns)}",
    );
    let board = ("b.xumt", BOARD);
    let files = [board, custom, board];
    let combined = check(BLINK, &files).unwrap().timing_json();
    assert_eq!(
        combined,
        check(BLINK, &[custom, board]).unwrap().timing_json()
    );
    assert_eq!(combined["clocks"][0]["default_waveform"], false);
    assert_eq!(
        combined["clocks"][0]["sources"].as_array().unwrap().len(),
        2
    );
    let bad = (
        "a.xumt",
        "timing for Blink {clock clk = period(20ns,rise=2ns,fall=10ns)}",
    );
    let forward = check(BLINK, &[board, bad]).unwrap_err();
    let reverse = check(BLINK, &[bad, board]).unwrap_err();
    assert_eq!(forward.code, "E_TIMING_CONFLICT");
    assert_eq!(forward.message, reverse.message);
    assert!(forward.message.contains("rise 2ns"));
    assert!(forward.message.contains("rise 0ns"));
}

#[test]
fn constraints_use_elaborated_constants_and_can_precede_a_clock_in_another_file() {
    let mut params = BTreeMap::new();
    params.insert("CLK_HZ".to_owned(), 100_000_000u32.into());
    let src = BLINK.replace(
        "sync rising",
        "timing require hz(CLK_HZ) == frequency(clk) sync rising",
    );
    let board =
        "timing for Blink { clock clk = hz(CLK_HZ) require hz(100000000) == frequency(clk) }";
    let c = compile_with_timing("b", &src, &params, &[("board", board)]).unwrap();
    assert_eq!(c.timing_json()["clocks"][0]["period_ns"], "10");
    assert_eq!(c.timing.requirements.len(), 2);
    let c = check(
        BLINK,
        &[("board", "timing for Blink { clock clk = hz(HALF) }")],
    )
    .unwrap();
    assert_eq!(c.timing_json()["clocks"][0]["period_ns"], "40");
    let e = check(&src, &[]).unwrap_err();
    assert_eq!(e.code, "E_TIMING_TARGET");
    let e = check(BLINK, &[("wrong.xumt", FAST)]).unwrap_err();
    assert_eq!(e.code, "E_TIMING_CONFLICT");
    assert_eq!(e.source.as_deref(), Some("wrong.xumt"));
    assert_eq!((e.at.line, e.at.column), (3, 5));
    for item in [
        "top.xum:1:14",
        "20ns",
        "wrong.xumt:2:5",
        "10ns",
        "Blink.clk",
    ] {
        assert!(e.message.contains(item), "{}", e.message);
    }
}

#[test]
fn bad_external_constraints_keep_their_own_source() {
    for (body, code) in [
        ("clock clk = hz(0)", "E_TIMING_VALUE"),
        ("clock clk = hz(tick)", "E_TIMING_VALUE"),
        ("clock clk = hz(UNKNOWN)", "E_TIMING_VALUE"),
        (
            "clock clk = period(10ns,rise=5ns,fall=5ns)",
            "E_TIMING_VALUE",
        ),
        (
            "clock clk = period(10ns,rise=6ns,fall=5ns)",
            "E_TIMING_VALUE",
        ),
        (
            "clock clk = period(10ns,rise=0ns,fall=10ns)",
            "E_TIMING_VALUE",
        ),
        (
            "clock clk = period(10ns,rise=0Hz,fall=5ns)",
            "E_TIMING_UNIT",
        ),
        ("clock clk = period(100MHz)", "E_TIMING_UNIT"),
        ("clock clk = 0.5NS", "E_TIMING_UNIT"),
        ("clock missing = 10ns", "E_TIMING_TARGET"),
        ("clock led = 10ns", "E_TIMING_TARGET"),
        ("require hz(1) == frequency(tick)", "E_TIMING_TARGET"),
        ("clock clk = 10ns input rst", "E_TIMING_UNSUPPORTED"),
        ("clock clk = ", "E_TIMING_VALUE"),
    ] {
        let text = format!("timing for Blink {{\n  {body}}}");
        let e = check(BLINK, &[("bad.xumt", &text)]).unwrap_err();
        assert_eq!(e.source.as_deref(), Some("bad.xumt"), "{body}");
        assert_eq!(e.at.line, 2, "{body}");
        assert_eq!(e.code, code, "{body}");
    }
    let e = check(BLINK, &[("wrong.xumt", &BOARD.replace("Blink", "Other"))]).unwrap_err();
    assert_eq!(e.code, "E_TIMING_TARGET");
    assert!(e.message.contains("Other") && e.message.contains("Blink"));
}

#[test]
fn one_input_with_two_active_edges_is_one_physical_source() {
    let src = include_str!("../examples/clocks/phases.xum")
        .replace("in clk: clock", "in clk: clock @period(1ns)");
    let report = check(&src, &[]).unwrap().timing_json();
    assert_eq!(report["clocks"].as_array().unwrap().len(), 1);
    assert_eq!(report["clocks"][0]["fall_ns"], "1/2");
    assert_eq!(report["exceptions"], json!([]));
}

#[test]
fn two_revisions_of_the_same_file_cannot_share_a_location() {
    let err = check(BLINK, &[("board.xumt", BOARD), ("board.xumt", FAST)]).unwrap_err();
    assert_eq!(err.code, "E_TIMING_FILE");
}

#[test]
fn invalid_period_on_multi_domain_data_is_not_a_missing_domain() {
    let src = include_str!("../examples/clocks/level.xum")
        .replace("data_in: bit @src", "data_in: bit @period(20ns)");
    let err = check(&src, &[]).unwrap_err();
    assert_eq!(err.code, "E_TIMING_TARGET");
    assert_eq!((err.at.line, err.at.column), (4, 21));
    assert!(err.message.contains("data_in"));
}
