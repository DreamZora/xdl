//! Read draft context from the same snapshot and fanout as the review.
use serde_json::{json, Value};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Command, Stdio};

const TOP: &str = "experiments/stage162/xumi.toml";
const RIGHT: &str = "panel.other.saved";

struct Work(PathBuf);
impl Work {
    fn new(id: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xumi-context-{id}-{}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
    fn write(&self, file: &str, text: &str) -> String {
        let path = self.0.join(file);
        fs::write(&path, text).unwrap();
        path.to_str().unwrap().to_owned()
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn xumi() -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.env_clear();
    cmd
}

fn assist(args: &[&str], code: i32) -> Value {
    let out = xumi().arg("assist").args(args).output().unwrap();
    assert_eq!(out.status.code(), Some(code), "{args:?}: {out:?}");
    serde_json::from_slice(&out.stdout).unwrap()
}

fn instance<'a>(report: &'a Value, path: &str) -> &'a Value {
    report["context"]["instances"]
        .as_array()
        .unwrap()
        .iter()
        .find(|instance| instance["path"] == path)
        .unwrap()
}

#[test]
fn plain_sources_list_real_calls_without_a_plan_or_focus() {
    let pair = "experiments/stage162/panel.xum";
    let capture = "experiments/stage162/capture.xum";
    let watch = "experiments/stage162/monitor.xum";
    let report = assist(&[pair, "--lib", capture, "--lib", watch, "--context"], 0);
    let context = &report["context"];
    assert_eq!(context["instance_count"], 4);
    assert_eq!(context["instances"][0]["path"], "panel");
    assert!(context["instances"][0]["definition"].is_string());
    assert!(context["instances"][0]["call"].is_null());
    for name in ["panel.first", "panel.other"] {
        assert_eq!(instance(&report, name)["parameters"]["MODE"], 1);
    }
    assert_eq!(context["example"]["topic"], "sync");
    assert!(context["criteria"].is_null());
    assert!(context["impact"].is_null());
}

#[cfg(all(feature = "interfaces", feature = "named-data"))]
#[test]
fn keep_logical_layout_and_clock_beyond_packed_width() {
    let report = assist(
        &[
            "examples/std/transport.xum",
            "--library-root",
            "stdlib",
            "--context",
            "--path",
            "transport.src_data",
        ],
        0,
    );
    let source = &report["context"]["signals"]["transport.src_data"];
    assert_eq!(source["width"], 5);
    assert_eq!(source["domain"], "tx");
    assert_eq!(source["interface"]["path"], "src.data");
    assert_eq!(source["layout"]["name"], "Item");
    assert_eq!(source["layout"]["fields"][1]["type"], "sint[4]");
    assert_eq!(
        instance(&report, "transport.make")["type_parameters"]["T"],
        source["layout"]
    );
}

#[test]
fn one_specialization_does_not_define_a_shared_source_edit() {
    let info = assist(&[TOP, "--context", "--path", RIGHT, "--limit", "1"], 0);
    let context = &info["context"];
    assert_eq!(context["format"], "xumi-edit-context-v1");
    assert_eq!(context["view"], "baseline");
    assert_eq!(context["truncated"], true);
    assert_eq!(
        context["impact"]["shared_signals"],
        json!(["panel.first.saved", RIGHT])
    );
    assert_eq!(
        context["impact"]["instance_outputs"],
        json!(["panel.any", "panel.right"])
    );
    assert_eq!(
        context["impact"]["shared_outputs"],
        json!(["panel.any", "panel.left", "panel.right"])
    );
    let signal = &context["signals"][RIGHT];
    assert_eq!(signal["type"], "bit");
    assert_eq!(signal["domain"], "default");
    assert_eq!(signal["driver"]["line"], 9);
    assert_eq!(
        signal["control"],
        json!(["panel.other.clk", "panel.other.rst"])
    );
    assert_eq!(instance(&info, "panel.other")["call"]["line"], 6);
    let files = context["files"].as_array().unwrap();
    assert!(files
        .iter()
        .any(|f| f["text"] == include_str!("../experiments/stage162/capture.xum")));
    assert!(files
        .iter()
        .any(|f| f["text"] == include_str!("../experiments/stage162/panel.xum")));
    let expanded = assist(&[TOP, "--context", "--path", RIGHT, "--example", "mux"], 0);
    assert_eq!(expanded["snapshot"], info["snapshot"]);
    assert_eq!(expanded["context"]["impact"], context["impact"]);
    let left = instance(&expanded, "panel.first");
    let right = instance(&expanded, "panel.other");
    assert_eq!(left["definition"], right["definition"]);
    assert_eq!(left["call"]["line"], 5);
    assert_eq!(left["call"]["controls"], json!({"clk":"clk","rst":"rst"}));
    assert_eq!(left["domains"]["default"]["edge"], "rising");
    assert_eq!(left["domains"]["default"]["reset"]["mode"], "sync");
    let example = &expanded["context"]["example"];
    let source = xumi().args(["explain", "mux"]).output().unwrap();
    assert!(source.status.success());
    assert_eq!(example["source"], String::from_utf8(source.stdout).unwrap());
    assert_eq!(example["topic"], "sync");
}

#[test]
fn workspace_identity_and_specialization_follow_the_current_configuration() {
    let w = Work::new("config");
    let top = "examples/mapping/xumi.toml";
    let query = |name: &str| {
        assist(
            &[
                top,
                "--context",
                "--config",
                name,
                "--path",
                "TraceTop.right.count",
            ],
            0,
        )
    };
    let shared = query("shared");
    let split = query("split");
    assert_eq!(instance(&shared, "TraceTop.right")["parameters"]["STEP"], 1);
    assert_eq!(instance(&split, "TraceTop.right")["parameters"]["STEP"], 3);
    assert_eq!(instance(&split, "TraceTop.right")["call"]["line"], 8);
    assert_eq!(instance(&split, "TraceTop.left")["parameters"]["STEP"], 1);
    assert_eq!(
        split["context"]["signals"]["TraceTop.right.count"]["type"],
        "uint[8]"
    );
    let output = xumi()
        .args(["project", top, "--plan", "--config", "split"])
        .output()
        .unwrap();
    assert!(output.status.success());
    let plan: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert!(plan["identity"].is_string());
    assert_eq!(split["project"]["identity"], plan["identity"]);
    assert_ne!(shared["snapshot"], split["snapshot"]);
    let saved = w.write("base.json", &shared.to_string());
    let stale = assist(
        &[top, "--context", "--config", "split", "--baseline", &saved],
        2,
    );
    assert_eq!(stale["diagnostic"]["code"], "E_STALE");
    assert!(stale.get("context").is_none());
    assert_eq!(query("shared"), shared);
}

#[test]
fn only_show_live_criteria_and_never_inherit_a_previous_draft() {
    let top = std::path::absolute("experiments/stage164/hold.xum").unwrap();
    let query = json!({"version":1,"top":top,"review":{
        "plan":"experiments/stage164/fix.json","context":true,"path":"value"
    }});
    let mut child = xumi()
        .arg("--session-v1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();
    let mut ask = |req: &Value| {
        writeln!(child.stdin.as_mut().unwrap(), "{req}").unwrap();
        serde_json::from_str::<Value>(&lines.next().unwrap().unwrap()).unwrap()
    };
    let base = ask(&query);
    let criteria = &base["context"]["criteria"];
    assert_eq!(criteria["intent"]["kind"], "fix");
    assert_eq!(criteria["intent"]["witness"], "stall");
    assert_eq!(
        criteria["intent"]["triggers"]["stall"]["inputs"],
        json!({"flush":1,"take":0})
    );
    assert_eq!(criteria["limits"]["register_bits"], 4);
    assert_eq!(base["review"]["context"]["first"]["index"], 3);
    let mut req = query.clone();
    req["review"]["baseline"] = base["snapshot"].clone();
    req["review"]["full"] = json!(true);
    let mut draft = |text: &str| {
        req["overlays"] = json!({(top.to_str().unwrap()):text});
        ask(&req)
    };
    let fixed = include_str!("../experiments/stage164/fixed.xum");
    let valid = draft(fixed);
    assert_eq!(valid["ok"], true);
    assert_eq!(valid["context"]["view"], "draft");
    assert_eq!(valid["context"]["files"][0]["text"], fixed);
    let invalid = draft(&fixed.replace("drive value = saved", "drive value = ghost"));
    assert_eq!(invalid["diagnostic"]["code"], "E_NAME");
    assert!(invalid.get("context").is_none());
    let partial = include_str!("../experiments/stage164/partial.xum");
    let rejected = draft(partial);
    assert_eq!(rejected["review"]["status"], "rejected");
    assert_eq!(rejected["context"]["files"][0]["text"], partial);
    assert_eq!(rejected["review"]["context"]["first"]["index"], 2);
    assert_eq!(
        rejected["review"]["selection"]["selected"]
            .as_array()
            .unwrap()
            .len(),
        3
    );
    let restored = ask(&query);
    assert_eq!(restored["context"], base["context"]);
    drop(child.stdin.take());
    assert_eq!(child.wait().unwrap().code(), Some(1));
}

#[test]
fn standalone_topic_errors_and_large_files_have_no_implicit_fallback() {
    let w = Work::new("large");
    let source = format!(
        "// {}\nmodule chip(in x:bit,out q:bit) {{ drive q=x }}\n",
        "x".repeat(8192)
    );
    let top = w.write("chip.xum", &source);
    let result = assist(
        &[&top, "--context", "--path", "q", "--example", "concat"],
        0,
    );
    let file = &result["context"]["files"][0];
    assert_eq!(result["context"]["example"]["topic"], "cat");
    assert_eq!(file["complete"], false);
    assert_eq!(file["lines"][0][0], 2);
    assert!(file.get("text").is_none());
    for args in [
        vec![top.as_str(), "--example", "concat"],
        vec![top.as_str(), "--context", "--example", "bad-topic"],
        vec![top.as_str(), "--context", "--config", "bad-config"],
        vec![top.as_str(), "--context", "--sim", "missing"],
        vec![top.as_str(), "--context", "--replace", "chip.xum=draft.xum"],
        vec![top.as_str(), "--context", "--path", "ghost"],
    ] {
        let rejected = assist(&args, 2);
        assert!(rejected.get("context").is_none());
        assert!(rejected["diagnostic"]["code"].is_string());
    }
}
