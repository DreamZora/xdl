//! A falling-edge register with two distinct input pins sharing one routed net.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

const CONTRACT: &str = r#"
format = "xumi-coverage-v1"
top = "T"
cells = { FF = 2 }
[model]
sources = ["ff.v"]
defines = []
files = { "ff.v" = "0000000000000000000000000000000000000000000000000000000000000000" }
[timing]
settings = { board = "test" }
clock = "slow"
edge = "negedge"
frequency_hz = 100000000
port = "y"
width = 1
through = []
[timing.capture]
type = "FF"
output = "Q"
clock = "C"
data = ["A", "B"]
parameters = {}
"#;

fn report() -> Value {
    let src = json!({"cell":"launch","port":"Q"});
    let dst = json!({"cell":"sink","port":"A"});
    json!({
        "fmax":{"slow":{"achieved":100,"constraint":100}},
        "detailed_net_timings":[{"driver":"launch","port":"Q","event":"negedge slow",
            "endpoints":[
                {"cell":"sink","port":"A","event":"negedge slow","delay":[2,4]},
                {"cell":"sink","port":"B","event":"negedge slow","delay":[2,4]}
            ]}],
        "critical_paths":[{"from":"negedge slow","to":"negedge slow","path":[
            {"type":"clk-to-q","from":src,"to":src,"delay":2},
            {"type":"routing","from":src,"to":dst,"delay":6},
            {"type":"setup","from":dst,"to":dst,"delay":2}
        ]}]
    })
}

struct Fixture(PathBuf);
impl Fixture {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi-coverage {name} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        fs::write(dir.join("plan.toml"), CONTRACT).unwrap();
        let design = json!({
            "settings":{"route":"1","board":"test","target_freq":"100000000"},
            "ports":{"y":{"direction":"output","bits":[4]}},
            "netnames":{"slow":{"bits":[1]}},
            "cells":{
                "launch":{"type":"FF","port_directions":{"Q":"output","C":"input"},
                    "connections":{"Q":[2],"C":[1]}},
                "sink":{"type":"FF","port_directions":{"Q":"output","C":"input","A":"input","B":"input"},
                    "connections":{"Q":[4],"C":[1],"A":[2],"B":[2]}}
            }
        });
        fs::write(
            dir.join("mapped.json"),
            json!({"modules":{"T":design}}).to_string(),
        )
        .unwrap();
        fs::write(
            dir.join("routed.json"),
            json!({"modules":{"top":design}}).to_string(),
        )
        .unwrap();
        Self(dir)
    }

    fn run(&self, report: &str, flags: &[&str]) -> Output {
        fs::write(self.0.join("report.json"), report).unwrap();
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args([
                "coverage",
                "plan.toml",
                "--netlist",
                "mapped.json",
                "--routed",
                "routed.json",
                "--report",
                "report.json",
            ])
            .args(flags)
            .output()
            .unwrap()
    }

    fn audit(&self, report: &Value) -> Value {
        let output = self.run(&report.to_string(), &[]);
        assert_eq!(output.status.code(), Some(1), "{output:?}");
        let row: Value = serde_json::from_slice(&output.stdout).unwrap();
        assert_eq!(row["binding"], "unchecked");
        assert_eq!(row["selected_checks_passed"], false);
        assert_eq!(row["functional_replay"], "not_run");
        row
    }

    fn reject(&self, report: &str, flags: &[&str], expected: &str) {
        let output = self.run(report, flags);
        assert_eq!(output.status.code(), Some(2), "{output:?}");
        assert!(output.stdout.is_empty());
        let error = String::from_utf8(output.stderr).unwrap();
        assert!(
            error.starts_with("E_COVERAGE:") && error.contains(expected),
            "{error}"
        );
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn missing_pins_are_not_dropped_from_the_denominator() {
    let f = Fixture::new("pins");
    let baseline = f.audit(&report());
    assert_eq!(baseline["timing"]["status"], "met");
    assert_eq!(baseline["timing"]["critical_ps"], 10000);
    assert_eq!(baseline["timing"]["required_pins"], 2);
    assert_eq!(baseline["model"]["status"], "missing_model");
    fs::write(f.0.join("ff.v"), "changed").unwrap();
    let mut wrong = report();
    wrong["detailed_net_timings"][0]["endpoints"][1]["event"] = json!("posedge slow");
    let audit = f.audit(&wrong);
    assert_eq!(audit["timing"]["status"], "incomplete");
    assert_eq!(
        audit["timing"]["missing"],
        json!([{"cell":"sink","port":"B"}])
    );
    assert_eq!(audit["model"]["status"], "model_mismatch");
    assert_eq!(f.audit(&json!({}))["timing"]["status"], "uncovered");
    wrong["fmax"]["slow"]["constraint"] = json!(12);
    assert_eq!(f.audit(&wrong)["timing"]["status"], "wrong_frequency");
}

#[test]
fn inconsistent_reports_are_errors_not_violations() {
    let f = Fixture::new("binding");
    let mut wrong = report();
    wrong["critical_paths"][0]["path"][0]["delay"] = json!(1);
    f.reject(&wrong.to_string(), &[], "critical path sum mismatch");
    let mut wrong = report();
    wrong["detailed_net_timings"][0]["driver"] = json!("sink");
    f.reject(&wrong.to_string(), &[], "wrong driver at sink.A");
    let mut duplicate = report();
    duplicate["detailed_net_timings"][0]["endpoints"][1]["port"] = json!("A");
    f.reject(&duplicate.to_string(), &[], "duplicate endpoint sink.A");
    f.reject(r#"{"fmax":{},"fmax":{}}"#, &[], "duplicate key");
    f.reject("{}", &["--elaborate"], "--iverilog");
    fs::write(f.0.join("receipt.json"), "{}").unwrap();
    f.reject(
        "{}",
        &["--receipt", "receipt.json"],
        "receipt does not match",
    );
    assert_eq!(f.audit(&report())["timing"]["measured_pins"], 2);
}
