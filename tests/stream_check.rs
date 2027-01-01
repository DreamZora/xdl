//! Exercise canonical project receipts separately from the JSONL wire
//! contract, using a small independent expected trace for each mode.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

struct Case(PathBuf);

impl Case {
    fn new(top: &str, source: &str, rows: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xumi stream {top} {}", std::process::id()));
        fs::create_dir(&path).unwrap();
        let case = Self(path);
        case.put("top.xum", source);
        case.put("input.jsonl", rows);
        case.put(
            "xumi.toml",
            &format!("version=1\ntop='{top}'\nsource='top.xum'\ntests={{test='input.jsonl'}}\n"),
        );
        case
    }

    fn put(&self, name: &str, text: &str) {
        fs::write(self.0.join(name), text).unwrap();
    }

    fn command(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0).env_clear();
        cmd
    }

    fn run(&self, args: &[&str], status: i32) -> Vec<u8> {
        let result = self.command().args(args).output().unwrap();
        assert_eq!(result.status.code(), Some(status), "{args:?}: {result:?}");
        if args[0] == "project" && status != 0 {
            assert!(result.stdout.is_empty());
            result.stderr
        } else {
            assert!(result.stderr.is_empty(), "{result:?}");
            result.stdout
        }
    }

    fn json(&self, args: &[&str], status: i32) -> Value {
        serde_json::from_slice(&self.run(args, status)).unwrap()
    }

    fn compare(&self, events: bool, mut expected: Vec<Value>) {
        let n = expected.len();
        let mut end = json!({"checked":n, "engine":"interpreter", "status":"ok"});
        end[if events { "events" } else { "samples" }] = n.into();
        expected.push(end.clone());
        let mode = if events { "--events" } else { "--sim" };
        let bytes: String = expected.iter().map(|r| format!("{r}\n")).collect();
        assert_eq!(
            self.run(&["top.xum", mode, "input.jsonl"], 0),
            bytes.as_bytes()
        );
        let mut command = vec!["project", "xumi.toml"];
        if events {
            command.push("--events");
        }
        let canonical = serde_json::to_string_pretty(&expected).unwrap() + "\n";
        let sha: String = Sha256::digest(canonical.as_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        end["sha256"] = sha.into();
        let report = self.json(&command, 0);
        assert_eq!(report["units"]["@root"]["traces"]["test"], end);

        let mut child = self
            .command()
            .arg("--session-v1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut input = child.stdin.take().unwrap();
        let request =
            json!({"version":1,"top":"top.xum", (mode.trim_start_matches('-')):"input.jsonl"});
        writeln!(input, "{request}").unwrap();
        drop(input);
        let out = child.wait_with_output().unwrap();
        assert!(out.status.success(), "{out:?}");
        let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(reply["trace"], Value::Array(expected));
    }
}

impl Drop for Case {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn count_before_separately_from_after_and_preserve_the_first_fault() {
    let reset = r#"{"inputs":{"rst":1,"clear":0,"enable":0},"expect":{"value":0}}"#;
    let take =
        r#"{"inputs":{"rst":0,"clear":0,"enable":1},"before":{"value":0},"expect":{"value":1}}"#;
    let hold = r#"{"inputs":{"rst":0,"clear":0,"enable":0},"before":{"value":1}}"#;
    let valid = format!("{reset}\r\n{take}");
    let case = Case::new(
        "Counter",
        include_str!("../examples/counter/next.xum"),
        &valid,
    );
    case.compare(
        false,
        vec![
            json!({"sample":1,"before":null,"after":{"value":0}}),
            json!({"sample":2,"before":{"value":0},"after":{"value":1}}),
        ],
    );

    let project = ["project", "xumi.toml"];
    let review = ["assist", "top.xum", "--review", "review.json", "--compact"];
    case.put(
        "review.json",
        r#"{"tests":[{"name":"partial","sim":"input.jsonl"}]}"#,
    );
    case.put("input.jsonl", &format!("{valid}\n{hold}\n"));
    assert_eq!(case.json(&project, 1)["code"], "E_TRACE");
    let context = case.json(&review, 0);
    assert!(context["review"]["context"]["first"].is_null());
    assert!(context["review"]["context"].get("blocked").is_none());

    let mismatch = hold.replace(r#""value":1"#, r#""value":0"#);
    case.put("input.jsonl", &format!("{valid}\n{mismatch}\ninvalid"));
    let error = case.json(&project, 1);
    assert_eq!(error["code"], "E_MISMATCH");
    let event = &error["diagnostic"]["event"];
    assert_eq!(event["index"], 3);
    assert_eq!(event["phase"], "before");
    assert_eq!(event["actual"], 1);
    assert_eq!(event["expected"], 0);
    let reviewed = case.json(&review, 0);
    let first = &reviewed["review"]["context"]["first"];
    assert_eq!(first["index"], 3);
    assert_eq!(first["phase"], "before");

    case.put(
        "input.jsonl",
        r#"{"inputs":{"rst":1,"clear":0,"enable":0}}"#,
    );
    let missing = case.json(&review, 2);
    assert!(missing["diagnostic"]["message"]
        .as_str()
        .unwrap()
        .contains("no expected observations"));
    case.put("input.jsonl", &valid);
    assert_eq!(case.json(&project, 0)["status"], "passed");
}

#[test]
fn event_digest_includes_the_initial_unknown_and_both_edges() {
    let case = Case::new(
        "TwoPhases",
        include_str!("../examples/clocks/phases.xum"),
        include_str!("../examples/clocks/phases.jsonl"),
    );
    let rows = [
        (None, None),
        (Some(1), None),
        (Some(1), None),
        (Some(1), Some(1)),
        (Some(1), Some(1)),
        (Some(0), Some(1)),
        (Some(0), Some(0)),
    ];
    case.compare(
        true,
        rows.iter()
            .enumerate()
            .map(|(i, (a, b))| json!({"event":i+1,"after":{"a_q":a,"b_q":b}}))
            .collect(),
    );
}

#[test]
fn canonical_port_order_does_not_change_declaration_order_on_failure() {
    let x = "340282366920938463463374607431768211456";
    let row = format!(r#"{{"inputs":{{"x":{x}}},"expect":{{"z":{x},"a":1}}}}"#);
    let case = Case::new(
        "Wide",
        "module Wide(in x:uint[129],out z:uint[129],out a:bit) {drive z=x drive a=bit_at(x,128)}",
        &row,
    );
    let wide: Value = serde_json::from_str(x).unwrap();
    case.compare(
        false,
        vec![json!({"sample":1,"before":null,"after":{"a":1,"z":wide}})],
    );
    let bad = format!(r#"{{"inputs":{{"x":{x}}},"expect":{{"z":0,"a":0}}}}"#);
    case.put("input.jsonl", &bad);
    let error = case.json(&["project", "xumi.toml"], 1);
    assert_eq!(error["diagnostic"]["event"]["signal"], "z");
    assert_eq!(error["diagnostic"]["event"]["actual"], wide);
}
