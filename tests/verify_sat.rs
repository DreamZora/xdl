//! Solver-independent boundary and replay checks through the public CLI.
use serde_json::{json, Value};
use std::fs;
use std::process::Command;

const ADDER: &str = "examples/adder/next.xum";

fn verify(args: &[&str], code: i32) -> Value {
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("verify")
        .args(args)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(code), "{output:?}");
    serde_json::from_slice(&output.stdout).unwrap()
}

#[test]
fn require_an_explicit_solver_and_comparable_interfaces() {
    for (args, reason) in [
        (vec![ADDER, "--spec", "spec.v"], "--yosys"),
        (
            vec![
                ADDER, "--equiv", ADDER, "--yosys", "missing", "--depth", "1",
            ],
            "depth",
        ),
        (
            vec![
                ADDER,
                "--equiv",
                "examples/elastic/next.xum",
                "--yosys",
                "missing",
            ],
            "interface mismatch",
        ),
        (
            vec![
                "examples/storage/ram.xum",
                "--spec",
                "spec.v",
                "--yosys",
                "missing",
            ],
            "memories",
        ),
    ] {
        let result = verify(&args, 2);
        assert_eq!(result["status"], "error");
        assert!(
            result["error"].as_str().unwrap().contains(reason),
            "{result}"
        );
    }
}

#[test]
fn replay_only_accepts_a_complete_prefix_ending_in_a_difference() {
    let file = std::env::temp_dir().join(format!("xumi sat {}.json", std::process::id()));
    let mut report = json!({
        "format":"xumi-verify-v1","module":"Adder","first":1,"last":1,
        "checks":{"equivalence":{
            "status":"counterexample","step":1,
            "inputs":[{"a":1,"b":2,"cin":1}],
            "replay":{"phase":"after","samples":[{"step":1,
                "actual":{"carry":0,"sum_out":3},"expected":{"carry":0,"sum_out":4}}]}
        }}
    });
    let run = |report: &Value, code| {
        fs::write(&file, report.to_string()).unwrap();
        verify(&["replay", ADDER, "--report", file.to_str().unwrap()], code)
    };
    let recovered = run(&report, 0);
    assert_eq!(recovered["status"], "sampled");
    assert_eq!(recovered["reproduced"], false);
    report["checks"]["equivalence"]["replay"]["samples"][0]["actual"]["sum_out"] = json!(4);
    assert!(run(&report, 2)["error"]
        .as_str()
        .unwrap()
        .contains("inconsistent"));
    report["checks"]["equivalence"]["inputs"] = json!([]);
    assert!(run(&report, 2)["error"]
        .as_str()
        .unwrap()
        .contains("incomplete"));
    fs::remove_file(file).unwrap();
}
