//! Public detection, independent exposure, and solver-independent replay.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Work(PathBuf);

impl Work {
    fn new(top: &str) -> Self {
        let dir = std::env::temp_dir().join(format!(
            "xumi mutants {} {}",
            std::process::id(),
            std::thread::current().name().unwrap()
        ));
        fs::create_dir(&dir).unwrap();
        let work = Self(dir);
        work.put("top.xum", top);
        work
    }

    fn put(&self, file: &str, text: &str) {
        fs::write(self.0.join(file), text).unwrap();
    }

    fn run(&self, plan: &Value, args: &[&str], code: i32) -> Value {
        self.put("audit.json", &plan.to_string());
        let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .args(["mutants", "top.xum", "--plan", "audit.json"])
            .args(args)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(code), "{out:?}");
        let value: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(value["format"], "xumi-mutants-v1");
        value
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn change(name: &str, from: &str, to: &str) -> Value {
    json!({"name":name,"file":"top.xum","changes":[[from,to]]})
}

#[test]
fn priority_hole_reduces_with_a_fresh_reference_and_rejects_stale_evidence() {
    let work = Work::new(include_str!(
        "../experiments/stage156hold/answers/press/review/3/press.xdl"
    ));
    let lane = include_str!("../experiments/stage156hold/answers/press/review/3/press_lane.xdl");
    work.put("lane.xum", lane);
    work.put(
        "delay.xum",
        include_str!("../experiments/stage156hold/press/sample_delay.xum"),
    );
    work.put(
        "six",
        include_str!("../experiments/stage156hold/press/public.jsonl"),
    );
    work.put(
        "pulse",
        include_str!("../docs/measurements/ai-edits/guard/press/directed.jsonl"),
    );
    let plan = json!({"tests":[{"name":"public","sim":"six"}],
        "probes":[{"name":"pulse","sim":"pulse"}],
        "mutants":[{"name":"stall","file":"lane.xum","changes":[
            ["flush ? 0 : (en ? d : sample)", "en ? (flush ? 0 : d) : sample"]]}]});
    let opts = ["--lib", "lane.xum", "--lib", "delay.xum"];
    let replay = [opts.as_slice(), &["--replay", "record"]].concat();
    let mut report = work.run(&plan, &opts, 1);
    assert_eq!(report["missed"], json!(["stall"]));
    let failure = &report["mutants"]["stall"]["probes"]["pulse"];
    assert_eq!(failure["first"]["index"], 5);
    assert_eq!(failure["reduced"]["indices"], json!([1, 3, 4, 5]));
    assert_eq!(failure["reduced"]["first"]["actual"], 14);
    assert_eq!(failure["reduced"]["rows"][1]["before"]["yl"], 0);
    assert_eq!(fs::read_to_string(work.0.join("lane.xum")).unwrap(), lane);
    work.put("record", &report.to_string());
    assert_eq!(work.run(&plan, &replay, 0)["solver_invoked"], false);
    work.put("lane.xum", &format!("// stale\n{lane}"));
    assert!(work.run(&plan, &replay, 2)["error"]
        .as_str()
        .unwrap()
        .contains("E_STALE"));
    work.put("lane.xum", lane);
    report["mutants"]["stall"]["probes"]["pulse"]["reduced"]["rows"][2]["inputs"]["clear"] =
        json!(0);
    work.put("record", &report.to_string());
    work.run(&plan, &replay, 2);
    let fixed = json!({"tests":[plan["tests"][0],plan["probes"][0]],"mutants":plan["mutants"]});
    assert_eq!(work.run(&fixed, &opts, 0)["detected"], json!(["stall"]));
}

#[test]
fn uncovered_inputs_and_invalid_mutants_are_not_kills() {
    let work = Work::new("module sink(in a: bit, out q: bit) { drive q = a }");
    work.put("zero", r#"{"inputs":{"a":0},"expect":{"q":0}}"#);
    let mut plan = json!({"tests":[{"name":"smoke","sim":"zero"}],"mutants":[
        change("typo","= a","= ghost"),change("noop","= a","= a"),
        change("stale","absent","= 1"),change("ambiguous","bit","uint[1]"),
        change("pin","in a: bit","in a: uint[1]"),
        change("constant","= a","= 0")]});
    let result = work.run(&plan, &[], 3);
    assert_eq!(result["detected"], json!([]));
    assert_eq!(result["missed"], json!([]));
    for key in ["typo", "noop", "stale", "ambiguous", "pin"] {
        assert_eq!(result["mutants"][key]["status"], "invalid");
    }
    assert_eq!(result["mutants"]["constant"]["status"], "unknown");
    work.run(&plan, &["--depth", "4"], 2);
    work.put("zero", r#"{"inputs":{"a":0},"expect":{"q":1}}"#);
    assert!(work.run(&plan, &[], 2)["error"]
        .as_str()
        .unwrap()
        .contains("reference"));
    plan["mutants"][0]["file"] = json!("zero");
    assert!(work.run(&plan, &[], 2)["error"]
        .as_str()
        .unwrap()
        .contains("not a project source"));
}

#[test]
fn calendar_separates_missed_mask_from_unsatisfiable_input_and_timeout() {
    let work = Work::new(include_str!("../experiments/stage152/cell.xum"));
    let mut calendar: Value =
        serde_json::from_str(include_str!("../experiments/stage152/cell.json")).unwrap();
    work.put("all", &calendar.to_string());
    calendar["events"][6]
        .as_object_mut()
        .unwrap()
        .remove("expect");
    calendar["events"][6]
        .as_object_mut()
        .unwrap()
        .remove("mask");
    work.put("low", &calendar.to_string());
    let mut plan = json!({"tests":[{"name":"low","calendar":"low"}],
        "mutants":[change("mask","save,mask)","save,3)")]});
    assert_eq!(
        work.run(&plan, &[], 3)["mutants"]["mask"]["status"],
        "bounded"
    );
    plan["probes"] = json!([{"name":"all","calendar":"all"}]);
    let bad = work.run(&plan, &[], 1);
    let missed = &bad["mutants"]["mask"];
    assert_eq!(missed["exposed_by"], json!(["all"]));
    assert_eq!(missed["probes"]["all"]["witness"]["step"], 7);
    assert_eq!(missed["probes"]["all"]["failed_paths"], 8);
    work.put("bad", &bad.to_string());
    work.run(&plan, &["--replay", "bad"], 0);
    let timeout = work.run(&plan, &["--timeout", "0.000000001"], 3);
    assert_eq!(timeout["mutants"]["mask"]["status"], "timeout");
    calendar["events"][0]["assume"] = json!({"w":1});
    work.put("all", &calendar.to_string());
    let unreachable = work.run(&plan, &[], 3);
    assert_eq!(unreachable["mutants"]["mask"]["status"], "unreachable");
}

#[test]
fn feedback_reduction_recomputes_responses_not_just_the_inputs() {
    let work = Work::new(include_str!("../experiments/stage146/dispatcher.xum"));
    work.put(
        "return.toml",
        include_str!("../experiments/stage146/return.toml"),
    );
    let plan = json!({"tests":[{"name":"ticket","bench":"return.toml"}],
        "mutants":[change("flip","done_b ? b :","done_b ? b ^ 1 :")]});
    let report = work.run(&plan, &[], 0);
    let fault = &report["mutants"]["flip"]["tests"]["ticket"];
    assert_eq!(fault["first"]["step"], 12);
    assert_eq!(fault["reduced"]["steps"], 4);
    assert_eq!(fault["reduced"]["trace"][3]["inputs"]["ticket"], 35);
    work.put("report", &report.to_string());
    assert_eq!(
        work.run(&plan, &["--replay", "report"], 0)["status"],
        "reproduced"
    );
}
