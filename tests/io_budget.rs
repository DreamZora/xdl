use serde_json::{json, Value};
use xumi::{compile_with_timing, dump, Compilation};

const COUNTER: &str = include_str!("../examples/counter/next.xum");
const DETAILS: &str = "output value relative rising(clk) {
    trace min 0.2ns max 0.6ns
    receiver setup 1ns hold 0.5ns
    clock_skew min 0ns max 0ns
}";
const DIRECT: &str = "output value relative rising(clk) min -0.3ns max 1.6ns";

fn check(src: &str, files: &[(&str, &str)]) -> xumi::Result<Compilation> {
    compile_with_timing("top.xum", src, &Default::default(), files)
}

fn board(body: &str) -> String {
    format!("timing for Counter {{\n  {body}\n  clock clk = 100MHz\n}}")
}

fn report(body: &str) -> Value {
    check(COUNTER, &[("board.xumt", &board(body))])
        .unwrap()
        .timing_json()
}

#[test]
fn direct_and_derived_output_match_without_changing_the_circuit() {
    let plain = check(COUNTER, &[]).unwrap();
    let detailed = check(COUNTER, &[("board.xumt", &board(DETAILS))]).unwrap();
    assert_eq!(dump(&plain.design), dump(&detailed.design));
    let report = detailed.timing_json();
    assert_eq!(report["sta"], "not_run");
    let mut output = report["io_budgets"][0].clone();
    assert_eq!(output["port"], "value");
    assert_eq!(output["direction"], "output");
    assert_eq!(output["width"], 4);
    assert_eq!(output["clock"], "clk");
    assert_eq!(output["edge"], "rising");
    assert_eq!(output["min_ns"], "-3/10");
    assert_eq!(output["max_ns"], "8/5");
    assert_eq!(
        output.as_object_mut().unwrap().remove("terms").unwrap(),
        json!({
            "trace_min_ns":"1/5", "trace_max_ns":"3/5", "setup_ns":"1", "hold_ns":"1/2",
            "skew_min_ns":"0", "skew_max_ns":"0"
        })
    );
    assert_eq!(output, self::report(DIRECT)["io_budgets"][0]);
}

#[test]
fn board_skew_uses_opposite_corners_and_receiver_times_can_be_signed() {
    let text = DETAILS
        .replace("1ns hold 0.5ns", "-0.1ns hold -0.2ns")
        .replace("0ns max 0ns", "-200ps max +300ps");
    let out = &report(&text)["io_budgets"][0];
    // 0.2 - (-0.2) - 0.3 vs 0.6 + (-0.1) - (-0.2)
    assert_eq!(out["min_ns"], "1/10");
    assert_eq!(out["max_ns"], "7/10");
    assert_eq!(out["terms"]["skew_min_ns"], "-1/5");
    assert_eq!(out["terms"]["skew_max_ns"], "3/10");
}

#[test]
fn input_uses_declared_edge_and_exact_signed_units_across_files() {
    let src = COUNTER.replace(
        "sync rising",
        "timing input enable relative falling(clk) min -0.000001ns max 0.002us sync rising",
    );
    let first = (
        "a.xumt",
        "timing for Counter {input enable relative falling(clk) min -1fs max 2000ps}",
    );
    let last = ("z.xumt", "timing for Counter {clock clk=10ns}");
    let result = check(&src, &[last, first]).unwrap().timing_json();
    assert_eq!(result, check(&src, &[first, last]).unwrap().timing_json());
    assert_eq!(result["unconstrained_io"], json!(["rst", "clear", "value"]));
    let list = result["io_budgets"].as_array().unwrap();
    assert_eq!(list.len(), 1);
    let input = &list[0];
    assert_eq!(input["direction"], "input");
    assert_eq!(input["edge"], "falling");
    assert_eq!(input["min_ns"], "-1/1000000");
    assert_eq!(input["max_ns"], "2");
    assert_eq!(input["sources"][0]["file"], "top.xum");
    assert_eq!(input["sources"][1]["file"], "a.xumt");
    assert!(input.get("terms").is_none());
}

#[test]
fn conflicts_preserve_both_locations_and_do_not_depend_on_file_order() {
    let a = board(DETAILS);
    for bad in [
        DIRECT.to_owned(),
        DETAILS.replace("rising", "falling"),
        DETAILS.replace("0.2ns", "0.3ns"),
        // Same final limits, different board model.
        DETAILS.replace("0.2ns", "0.3ns").replace("0.5ns", "0.6ns"),
    ] {
        let b = board(&bad);
        let left = ("a.xumt", a.as_str());
        let right = ("b.xumt", b.as_str());
        let err = check(COUNTER, &[left, right]).unwrap_err();
        assert_eq!(err.code, "E_TIMING_CONFLICT");
        assert_eq!(err.source.as_deref(), Some("b.xumt"));
        assert_eq!(
            err.message,
            check(COUNTER, &[right, left]).unwrap_err().message
        );
        for text in ["Counter.value", "a.xumt:2:3", "b.xumt:2:3"] {
            assert!(err.message.contains(text), "{err:?}");
        }
    }
    let eq = board(&DETAILS.replace("0.5ns", "500ps"));
    let merged = check(COUNTER, &[("a", &a), ("b", &eq)])
        .unwrap()
        .timing_json();
    assert_eq!(
        merged["io_budgets"][0]["sources"].as_array().unwrap().len(),
        2
    );
}

#[test]
fn invalid_bounds_and_dimensions_are_reported_in_the_board_file() {
    for (entry, code) in [
        (DIRECT.replace("-0.3ns", "2ns"), "E_TIMING_VALUE"),
        (DIRECT.replace("1.6ns", "1MHz"), "E_TIMING_UNIT"),
        (DETAILS.replace("0.2ns", "-0.2ns"), "E_TIMING_VALUE"),
        (DETAILS.replace("0.2ns", "0.7ns"), "E_TIMING_VALUE"),
        (DETAILS.replace("0ns max", "1ns max"), "E_TIMING_VALUE"),
        (DETAILS.replace("hold 0.5ns", "hold -2ns"), "E_TIMING_VALUE"),
        (DETAILS.replace("setup 1ns", "setup 1Hz"), "E_TIMING_UNIT"),
        (DETAILS.replace("0ns max", "0GHz max"), "E_TIMING_UNIT"),
    ] {
        let e = check(COUNTER, &[("io.xumt", &board(&entry))]).unwrap_err();
        assert_eq!(e.code, code, "{e:?}");
        assert_eq!(e.source.as_deref(), Some("io.xumt"));
    }
}

#[test]
fn only_top_data_ports_and_declared_primary_clocks_are_eligible() {
    for endpoint in [
        "input rst",
        "input clk",
        "input value",
        "output enable",
        "output count",
        "output missing",
    ] {
        let entry = DIRECT.replace("output value", endpoint);
        for source in [
            COUNTER.to_string(),
            COUNTER.replace("rst: bit", "rst: reset"),
        ] {
            let e = check(&source, &[("bad.xumt", &board(&entry))]).unwrap_err();
            assert_eq!(e.code, "E_TIMING_TARGET", "{endpoint}: {e:?}");
            assert_eq!(e.source.as_deref(), Some("bad.xumt"));
        }
    }
    for file in [
        format!("timing for Counter {{ {DIRECT} }}"),
        board(&DIRECT.replace("(clk)", "(enable)")),
        board(&DIRECT.replace("(clk)", "(no_clk)")),
    ] {
        let e = check(COUNTER, &[("io.xumt", &file)]).unwrap_err();
        assert_eq!(e.code, "E_TIMING_TARGET", "{file}: {e:?}");
    }
}

#[test]
fn same_clock_frequency_does_not_make_reference_ports_interchangeable() {
    let src = include_str!("../examples/clocks/level.xum");
    let file = "timing for LevelBridge {
        clock clk_src = 50MHz
        clock clk_dst = 50MHz
        input data_in relative rising(clk_src) min -1ps max -1ps
        input data_in relative rising(clk_dst) min -1ps max -1ps
    }";
    let err = check(src, &[("refs.xumt", file)]).unwrap_err();
    assert_eq!(err.code, "E_TIMING_CONFLICT");
    for text in ["clk_src", "clk_dst", "refs.xumt:4:", "refs.xumt:5:"] {
        assert!(err.message.contains(text), "{err:?}");
    }
}
