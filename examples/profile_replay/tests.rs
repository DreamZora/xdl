use super::*;

fn fixture(name: &str, width: u32) -> Case {
    Case {
        sources: vec![format!(
            "{}/examples/{name}/next.xdl",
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
    assert_eq!(r["instrumented"], cfg!(feature = "profile-replay"));
    if cfg!(feature = "profile-replay") {
        assert_eq!(r["settles"], 5);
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
    let output = encode(&[Sample {
        before: None,
        after: decode(row).unwrap().remove(0).expect,
    }]);
    assert_eq!(result["encoded_bytes"], output.len());
    assert!(std::str::from_utf8(&output)
        .unwrap()
        .contains(r#""sum_out":36893488147419103231"#));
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
