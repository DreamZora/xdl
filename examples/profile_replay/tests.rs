use super::*;
use std::collections::BTreeMap;
use xumi::sim::Values;

fn fixture(name: &str, width: u32) -> Case {
    Case {
        images: Default::default(),
        sources: vec![format!(
            "{}/examples/{name}/next.xum",
            env!("CARGO_MANIFEST_DIR")
        )],
        params: BTreeMap::from([("W".to_string(), width.into())]),
    }
}

const COUNTER: &str = r#"{"inputs":{"rst":1,"clear":0,"enable":0},"expect":{"value":0}}
{"inputs":{"rst":0,"clear":0,"enable":1},"before":{"value":0},"expect":{"value":1}}
{"inputs":{"rst":1,"clear":0,"enable":0},"before":{"value":1},"expect":{"value":0}}"#;

#[test]
fn checks_both_observations_even_on_repeated_reset() {
    let run = |text| measure(fixture("counter", 4), text);
    let r = run(COUNTER).unwrap();
    assert_eq!(r["samples"], 3);
    assert_eq!(r["capture"], "slots");
    assert_eq!(r["arithmetic"], "u64");
    assert_eq!(r["instrumented"], cfg!(feature = "profile-replay"));
    if cfg!(feature = "profile-replay") {
        assert_eq!(r["settles"], 5);
        assert!(
            r["validate_ns"].as_u64().unwrap() + r["drive_ns"].as_u64().unwrap()
                <= r["dispatch_ns"].as_u64().unwrap()
        );
        for key in ["allocations", "allocated_bytes"] {
            assert!(r[key].as_u64().unwrap() > 0);
        }
        let total: u64 = ["settle_ns", "observe_ns", "dispatch_ns", "commit_ns"]
            .iter()
            .map(|key| r[key].as_u64().unwrap())
            .sum();
        assert_eq!(r["kernel_ns"], total);
    } else {
        assert!(r.get("settles").is_none());
    }
    let stale = COUNTER.replace(r#""before":{"value":1}"#, r#""before":{"value":0}"#);
    let missing = COUNTER.replace(r#""before":{"value":1},"#, "");
    let wrong = COUNTER.replace(r#""expect":{"value":1}"#, r#""expect":{"value":0}"#);
    for text in [&stale, &missing] {
        assert!(run(text).unwrap_err().contains("sample 3 before"));
    }
    assert!(run(&wrong).unwrap_err().contains("sample 2 after"));
}

#[test]
fn full_width_input_expectation_and_wire_output() {
    let row = r#"{"inputs":{"a":36893488147419103231,"b":36893488147419103231,"cin":1},"expect":{"sum_out":36893488147419103231,"carry":1}}"#;
    let result = measure(fixture("adder", 65), row).unwrap();
    assert_eq!(result["arithmetic"], "u128");
    let zero = r#"{"inputs":{"a":0,"b":0,"cin":0},"expect":{"sum_out":0,"carry":0}}"#;
    assert_eq!(
        measure(fixture("adder", 128), zero).unwrap()["arithmetic"],
        "biguint"
    );
    let design = xumi::compile(
        "input.xum",
        include_str!("../adder/next.xum"),
        &fixture("adder", 65).params,
    )
    .unwrap();
    let mut sim = Interpreter::new(&design).unwrap();
    let names: Vec<_> = sim.outputs().map(|s| s.name.as_str()).collect();
    assert_eq!(names, ["sum_out", "carry"]);
    let rows = decode(row).unwrap();
    let trace = replay(&mut sim, &rows, false).unwrap();
    assert_eq!(trace.has_before, [false]);
    assert_eq!(trace.values.len(), 2);
    let output = encode("interpreter", &names, &trace);
    assert_eq!(result["encoded_bytes"], output.len());
    assert_eq!(
        std::str::from_utf8(&output).unwrap(),
        r#"{"after":{"carry":1,"sum_out":36893488147419103231},"before":null,"sample":1}
{"checked":1,"engine":"interpreter","samples":1,"status":"ok"}
"#
    );
    if cfg!(feature = "profile-replay") {
        assert_eq!(result["settles"], 1);
        assert_eq!(result["commit_ns"], 0);
    }
}

#[test]
fn malformed_or_unchecked_streams_are_rejected() {
    for text in [
        "",
        r#"{"inputs":{}}"#,
        r#"{"inputs":{"x":1,"x":1},"expect":{}}"#,
        r#"{"inputs":{"x":false},"expect":{}}"#,
        r#"{"inputs":{},"expect":{"x":0.5}}"#,
        r#"{"inputs":{},"before":null,"expect":{}}"#,
        r#"[{},null,{}]"#,
    ] {
        assert!(decode(text).is_err(), "{text}");
    }
}

#[test]
fn retained_slots_match_all_rows_and_report_the_earliest_bad_phase() {
    let design = xumi::compile(
        "input.xum",
        include_str!("../counter/next.xum"),
        &fixture("counter", 4).params,
    )
    .unwrap();
    let mut sim = Interpreter::new(&design).unwrap();
    let names = ["value"];
    let mut rows = decode(COUNTER).unwrap();
    let trace = replay(&mut sim, &rows, true).unwrap();
    assert_eq!(trace.has_before, [false, true, true]);
    assert_eq!(trace.values.len(), 5);
    check(&rows, &names, &trace).unwrap();
    rows[2].expect.insert("extra".to_owned(), 0u32.into());
    assert!(check(&rows, &names, &trace)
        .unwrap_err()
        .contains("sample 3 after"));
    rows[2].before = None;
    assert!(check(&rows, &names, &trace)
        .unwrap_err()
        .contains("sample 3 before"));
    rows[1].expect.clear();
    assert!(check(&rows, &names, &trace)
        .unwrap_err()
        .contains("sample 2 after"));
    rows[0].before = Some(Values::new());
    assert!(check(&rows, &names, &trace)
        .unwrap_err()
        .contains("sample 1 before"));
}

#[test]
fn repeated_models_check_every_observation_with_fresh_state() {
    for reverse in [false, true] {
        let result = repeat(fixture("counter", 4), COUNTER, reverse);
        if cfg!(feature = "profile-replay") {
            assert!(result.is_err());
            continue;
        }
        let result = result.unwrap();
        assert_eq!(result["first"], if reverse { "shared" } else { "fresh" });
        for mode in ["fresh", "shared"] {
            let rows = result[mode].as_array().unwrap();
            assert_eq!(rows.len(), 2);
            for row in rows {
                assert_eq!(row["samples"], 3);
                assert_eq!(row["instructions"], 3);
                assert_eq!(row["slots"], 10);
                assert_eq!(row["encoded_bytes"], result["fresh"][0]["encoded_bytes"]);
            }
        }
    }
}
