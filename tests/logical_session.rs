//! The library key is resolved by the caller, never by probing the filesystem.
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Output, Stdio};

const TOP: &str = r#"import common.math as M
module Top(in d: bit, out y: bit) {
    inst old = Forward(d = d)
    inst x = M.Buffer(d = old.y)
    drive y = x.y
}"#;
const BUFFER: &str = r#"import logic.prims
module Buffer(in d: bit, out y: bit) {
    inst x = prims.Leaf(d = d)
    drive y = x.y
}"#;
const LEGACY: &str = "module Forward(in d: bit, out y: bit) { drive y = d }";
const LEAF: &str = "module Leaf(in d: bit, out y: bit) { drive y = d }";
const MATH: &str = r#"library Arithmetic { export Buffer from "Buffer.xdl" }"#;
const PRIMS: &str = r#"library Logic { export Leaf from "Leaf.xdl" }"#;
const CLI: &[&str] = &[
    "design/Top.xdl",
    "--lib",
    "Forward.xdl",
    "--library",
    "common.math=math/entry.xdl",
    "--library",
    "logic.prims=a/entry.xdl",
];

struct Fixture(PathBuf);

impl Fixture {
    fn new(label: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xdl-logical-{}-{label}", std::process::id()));
        fs::create_dir(&path).unwrap();
        let p = Self(path);
        for (name, data) in [
            ("design/Top.xdl", TOP),
            ("Forward.xdl", LEGACY),
            ("math/entry.xdl", MATH),
            ("math/Buffer.xdl", BUFFER),
            ("a/entry.xdl", PRIMS),
            ("a/Leaf.xdl", LEAF),
            ("b/entry.xdl", PRIMS),
            ("b/Leaf.xdl", &LEAF.replace("= d", "= !d")),
            ("run.jsonl", r#"{"inputs":{"d":1}}"#),
        ] {
            let dest = p.0.join(name);
            fs::create_dir_all(dest.parent().unwrap()).unwrap();
            fs::write(dest, data).unwrap();
        }
        p
    }

    fn cmd(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xdl"));
        cmd.current_dir(&self.0).env_clear();
        cmd
    }

    fn run(&self, args: &[&str], input: &str) -> Output {
        let mut child = self
            .cmd()
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        writeln!(child.stdin.take().unwrap(), "{input}").unwrap();
        child.wait_with_output().unwrap()
    }

    fn session(&self, requests: &[Value]) -> Vec<Value> {
        let lines = requests
            .iter()
            .map(Value::to_string)
            .collect::<Vec<_>>()
            .join("\n");
        let out = self.run(&["--session-v1"], &lines);
        assert!(out.stderr.is_empty(), "{out:?}");
        let replies = serde_json::Deserializer::from_slice(&out.stdout)
            .into_iter::<Value>()
            .map(Result::unwrap)
            .collect::<Vec<_>>();
        assert_eq!(replies.len(), requests.len());
        assert_eq!(
            out.status.success(),
            replies.iter().all(|r| r["ok"] == true)
        );
        replies
    }

    fn emit(&self, target: &str) -> Value {
        let out = self
            .cmd()
            .args(CLI)
            .args(["--emit", target])
            .output()
            .unwrap();
        assert!(out.status.success(), "{out:?}");
        if target == "sv" {
            Value::String(String::from_utf8(out.stdout).unwrap())
        } else {
            serde_json::from_slice(&out.stdout).unwrap()
        }
    }

    fn replay(&self, bundle: &Value, verify: bool) -> Value {
        fs::write(self.0.join("bundle.json"), bundle.to_string()).unwrap();
        let mut cmd = self.cmd();
        cmd.args(["--replay-bundle", "bundle.json"]);
        if verify {
            cmd.arg("--verify-files");
        }
        let out = cmd.output().unwrap();
        let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(out.status.success(), reply["ok"] == true);
        reply
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn request() -> Value {
    json!({"version":1, "top":"design/Top.xdl","libs":["Forward.xdl"],"sim":"run.jsonl",
           "libraries":{"common.math":"math/entry.xdl","logic.prims":"a/entry.xdl","unused":"absent.xdl"},
           "emit":["ir","sv","map","sources"]})
}

#[test]
fn explicit_bindings_are_per_request_and_transitive() {
    let p = Fixture::new("switch");
    let a = request();
    let mut b = request();
    b["libraries"]["logic.prims"] = json!(p.0.join("b/entry.xdl"));
    let mut missing = request();
    missing["libraries"]
        .as_object_mut()
        .unwrap()
        .remove("logic.prims");
    let replies = p.session(&[a.clone(), a.clone(), b.clone(), missing, a]);
    for (i, expected) in [(0, 1), (1, 1), (2, 0), (4, 1)] {
        assert_eq!(replies[i]["ok"], true, "{}", replies[i]);
        assert_eq!(replies[i]["trace"][0]["after"]["y"], expected);
    }
    assert_eq!(replies[1]["rebuilt"], json!([]));
    assert_eq!(replies[3]["diagnostic"]["code"], "E_IMPORT");
    assert_eq!(
        replies[3]["diagnostic"]["primary"]["file"],
        "math/Buffer.xdl"
    );
    assert_eq!(replies[2]["artifacts"], p.session(&[b])[0]["artifacts"]);
    assert_eq!(replies[0]["artifacts"], replies[4]["artifacts"]);
    for target in ["ir", "sv", "map", "sources"] {
        assert_eq!(replies[0]["artifacts"][target], p.emit(target));
    }
    let inventory = p.emit("sources");
    assert_eq!(inventory["files"].as_array().unwrap().len(), 6);
    let old = p.run(&[CLI, &["--session"]].concat(), r#"{"emit":"ir"}"#);
    assert!(old.status.success(), "{old:?}");
    let answer: Value = serde_json::from_slice(&old.stdout).unwrap();
    assert_eq!(answer["ir"], p.emit("ir"));
}

#[test]
fn mapped_inputs_are_captured_and_replay_uses_only_the_embedded_graph() {
    let p = Fixture::new("bundle");
    fs::write(
        p.0.join("run.jsonl"),
        r#"{"inputs":{"d":1}}
{"inputs":{"d":0},"expect":{"y":1}}"#,
    )
    .unwrap();
    let mut q = request();
    q["capture"] = json!(true);
    q["stream_trace"] = json!(true);
    let reply = p.session(&[q.clone()]).pop().unwrap();
    assert_eq!(reply["diagnostic"]["code"], "E_MISMATCH", "{reply}");
    let bundle = &reply["bundle"];
    assert_eq!(bundle["request"], q);
    assert_eq!(bundle["files"].as_array().unwrap().len(), 7);
    assert_eq!(p.replay(bundle, true)["reproduced"], true);
    let mut modified = bundle.clone();
    modified["request"]["libraries"]["logic.prims"] = json!("b/entry.xdl");
    assert_eq!(p.replay(&modified, false)["diagnostic"]["code"], "E_BUNDLE");
    fs::remove_dir_all(p.0.join("a")).unwrap();
    assert_eq!(p.replay(bundle, true)["diagnostic"]["code"], "E_STALE");
    assert_eq!(p.replay(bundle, false)["reproduced"], true);
}

#[test]
fn editor_inputs_can_supply_an_entry_and_a_member_without_disk_files() {
    let p = Fixture::new("buffers");
    fs::remove_dir_all(p.0.join("a")).unwrap();
    let mut q = request();
    let absent = p.session(&[q.clone()]).pop().unwrap();
    assert_eq!(absent["diagnostic"]["code"], "E_IO", "{absent}");
    assert_eq!(absent["diagnostic"]["primary"]["file"], "a/entry.xdl");
    assert_eq!(absent["diagnostic"]["secondary"]["file"], "math/Buffer.xdl");
    q["overlays"] = json!({(p.0.join("a/entry.xdl").to_str().unwrap()):PRIMS,
                        (p.0.join("a/Leaf.xdl").to_str().unwrap()):LEAF});
    let reply = p.session(&[q]).pop().unwrap();
    assert_eq!(reply["trace"][0]["after"]["y"], 1, "{reply}");
}

#[test]
fn duplicate_keys_and_invalid_bindings_fail_before_loading() {
    let p = Fixture::new("invalid");
    for invalid in [
        "no_equals",
        "=A.xdl",
        "bad..key=A.xdl",
        "x.0=D.xdl",
        "é=A.xdl",
        "x=",
        "x=.xdl",
        "x=entry.sv",
        "common.math=second.xdl",
    ] {
        let out = p
            .cmd()
            .args(CLI)
            .args(["--library", invalid])
            .output()
            .unwrap();
        assert!(!out.status.success(), "{invalid}");
        assert!(
            String::from_utf8(out.stderr).unwrap().contains("E_LIBRARY"),
            "{invalid}"
        );
    }
    for libraries in [
        "null",
        "[]",
        r#"{"bad.":"a.xdl"}"#,
        r#"{"key":1}"#,
        r#"{"key":"x.txt"}"#,
        r#"{"k":"one.xdl","k":"two.xdl"}"#,
    ] {
        let line = format!(r#"{{"version":1,"top":"missing","libraries":{libraries}}}"#);
        let out = p.run(&["--session-v1"], &line);
        let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(reply["diagnostic"]["code"], "E_REQUEST", "{reply}");
    }
}
