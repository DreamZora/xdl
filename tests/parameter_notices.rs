//! A coverage notice belongs to a completed request, never to its artifacts or trace.
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Output, Stdio};

const MODULE: &str = "module Demo[W: pos = 8](in d: uint[W], out q: uint[W])
@verified(W == 8)
{ drive q = d }";
const PAIR: &str = "module Pair(in a: uint[9], in b: uint[9], in c: uint[10],
                             out u: uint[9], out v: uint[9], out w: uint[10]) {
    inst first = Demo[W=9](d=a)
    inst second = Demo[W=9](d=b)
    inst third = Demo[W=10](d=c)
    drive u = first.q
    drive v = second.q
    drive w = third.q
}";
const ROWS: &str = r#"{"inputs":{"d":5},"expect":{"q":5}}
{"inputs":{"d":6},"expect":{"q":6}}
"#;
const CODE: &str = "N_UNVERIFIED_PARAMS";

struct Fixture(PathBuf);

impl Fixture {
    fn new(label: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi-notices-{}-{label}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let fixture = Self(dir);
        fixture.write("Demo.xum", MODULE);
        fixture.write("ok.jsonl", ROWS);
        fixture.write("bad.jsonl", &ROWS.replace("\"q\":6", "\"q\":5"));
        fixture
    }

    fn write(&self, path: &str, text: &str) {
        fs::write(self.0.join(path), text).unwrap();
    }

    fn cmd(&self) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_xumi"));
        command.current_dir(&self.0).env_clear();
        command
    }

    fn run(&self, args: &[&str], success: bool) -> Output {
        let output = self.cmd().args(args).output().unwrap();
        assert_eq!(output.status.success(), success, "{args:?}: {output:?}");
        output
    }

    fn session(&self, args: &[&str], requests: &[Value], success: bool) -> Vec<Value> {
        let mut child = self
            .cmd()
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let mut input = child.stdin.take().unwrap();
        for request in requests {
            writeln!(input, "{request}").unwrap();
        }
        drop(input);
        let out = child.wait_with_output().unwrap();
        assert_eq!(out.status.success(), success, "{out:?}");
        assert!(out.stderr.is_empty(), "{out:?}");
        let replies: Vec<_> = String::from_utf8(out.stdout)
            .unwrap()
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(replies.len(), requests.len());
        replies
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn check_text(out: &Output) {
    let text = std::str::from_utf8(&out.stderr).unwrap();
    assert_eq!(text.lines().count(), 1, "{text}");
    assert!(text.starts_with("Demo.xum:2:"), "{text}");
    assert!(text.contains(&format!(": NOTICE {CODE}:")), "{text}");
    assert!(!String::from_utf8_lossy(&out.stdout).contains(CODE));
}

fn check_notice(notice: &Value, path: &str, width: u32) {
    assert_eq!(notice["code"], CODE, "{notice}");
    assert_eq!(notice["source"], "Demo.xum");
    assert_eq!(notice["module"], "Demo");
    assert_eq!(notice["instance"], path);
    assert_eq!(notice["parameters"], json!({"W":width}));
    assert_eq!(notice["at"]["line"], 2);
    assert!(notice["at"]["column"].as_u64().unwrap() > 0);
    assert!(!notice["message"].as_str().unwrap().is_empty());
}

#[test]
fn cli_keeps_output_files_receipts_and_batched_traces_clean() {
    let p = Fixture::new("cli");
    assert!(p.run(&["Demo.xum", "--emit", "sv"], true).stderr.is_empty());
    let rtl = p.run(&["Demo.xum", "-P", "W=9", "--emit", "sv"], true);
    check_text(&rtl);
    assert!(String::from_utf8(rtl.stdout).unwrap().contains("[8:0]"));
    let map = p.run(
        &["Demo.xum", "-P", "W=9", "--emit", "map", "-o", "map.json"],
        true,
    );
    check_text(&map);
    assert!(map.stdout.is_empty());
    assert!(!fs::read_to_string(p.0.join("map.json"))
        .unwrap()
        .contains(CODE));
    let receipt = p.run(&["Demo.xum", "-P", "W=9", "--verify-map", "map.json"], true);
    check_text(&receipt);
    assert_eq!(
        serde_json::from_slice::<Value>(&receipt.stdout).unwrap()["ok"],
        true
    );
    for mode in ["--sim", "--events"] {
        let out = p.run(
            &[
                "Demo.xum",
                "-P",
                "W=9",
                mode,
                "ok.jsonl",
                "--batch-size",
                "8",
            ],
            true,
        );
        check_text(&out);
        assert_eq!(
            out.stdout,
            p.run(&["Demo.xum", mode, "ok.jsonl"], true).stdout
        );
        let failed = p.run(
            &[
                "Demo.xum",
                "-P",
                "W=9",
                mode,
                "bad.jsonl",
                "--batch-size",
                "8",
            ],
            false,
        );
        let message = String::from_utf8(failed.stderr).unwrap();
        assert!(
            message.contains("E_MISMATCH") && !message.contains(CODE),
            "{message}"
        );
        assert_eq!(String::from_utf8(failed.stdout).unwrap().lines().count(), 1);
    }
    let failed = p.run(&["Demo.xum", "-P", "W=9", "-o", "Demo.xum"], false);
    assert!(!String::from_utf8(failed.stderr).unwrap().contains(CODE));
}

#[test]
fn both_sessions_report_hot_specializations_and_drop_stale_notices() {
    let p = Fixture::new("params");
    let mut requests = [9, 9, 8, 0, 10].map(|width| json!({"params":{"W":width}}));
    let legacy = p.session(&["Demo.xum", "--session"], &requests, false);
    for request in &mut requests {
        request["version"] = json!(1);
        request["top"] = json!("Demo.xum");
    }
    let v1 = p.session(&["--session-v1"], &requests, false);
    for rows in [&legacy, &v1] {
        for (i, width) in [(0, 9), (1, 9), (4, 10)] {
            assert_eq!(rows[i]["ok"], true);
            assert_eq!(rows[i]["notices"].as_array().unwrap().len(), 1);
            check_notice(&rows[i]["notices"][0], "Demo", width);
        }
        assert_eq!(rows[1]["rebuilt"], json!([]));
        assert_eq!(rows[1]["reused"], json!(["Demo"]));
        assert_eq!(rows[2]["ok"], true);
        assert_eq!(rows[3]["ok"], false);
        for i in [2, 3] {
            assert!(rows[i].get("notices").is_none());
        }
    }
    assert_eq!(legacy[0]["notices"], v1[0]["notices"]);
    assert_eq!(v1[3]["diagnostic"]["code"], "E_PARAM");
}

#[test]
fn only_one_notice_per_distinct_specialization_across_all_artifacts() {
    let p = Fixture::new("children");
    p.write("Pair.xum", PAIR);
    let args = ["Pair.xum", "--lib", "Demo.xum"];
    let text = String::from_utf8(p.run(&args, true).stderr).unwrap();
    assert_eq!(text.matches(CODE).count(), 2, "{text}");
    let req = json!({"version":1,"top":"Pair.xum","libs":["Demo.xum"],"emit":["sv","v","ir"]});
    let mut edited = req.clone();
    edited["overlays"] =
        json!({p.0.join("Demo.xum").to_str().unwrap():MODULE.replace("W == 8", "W >= 9")});
    let rows = p.session(&["--session-v1"], &[req.clone(), edited, req], true);
    for i in [0, 2] {
        assert_eq!(rows[i]["artifacts"].as_object().unwrap().len(), 3);
        let notices = rows[i]["notices"].as_array().unwrap();
        assert_eq!(notices.len(), 2);
        for (path, w) in [("Pair.first", 9), ("Pair.third", 10)] {
            let n = notices.iter().find(|n| n["instance"] == path).unwrap();
            check_notice(n, path, w);
        }
    }
    assert!(rows[1].get("notices").is_none());
}

#[test]
fn trace_success_gets_notices_but_captured_failure_and_replay_preserve_first_error() {
    let p = Fixture::new("trace");
    let buffered =
        json!({"version":1,"top":"Demo.xum","params":{"W":9},"sim":"ok.jsonl","capture":true});
    let mut streamed = buffered.clone();
    streamed["stream_trace"] = json!(true);
    let mut failed = streamed.clone();
    failed["sim"] = json!("bad.jsonl");
    let rows = p.session(
        &["--session-v1"],
        &[buffered, streamed.clone(), failed, streamed],
        false,
    );
    for i in [0, 1, 3] {
        assert_eq!(rows[i]["trace"].as_array().unwrap().len(), 3);
        assert_eq!(rows[i]["trace"], rows[0]["trace"]);
        assert_eq!(rows[i]["notices"], rows[0]["notices"]);
        check_notice(&rows[i]["notices"][0], "Demo", 9);
        assert!(rows[i].get("bundle").is_none());
    }
    assert_eq!(rows[1]["plan_reused"], true);
    assert_eq!(rows[2]["diagnostic"]["code"], "E_MISMATCH");
    assert_eq!(rows[2]["trace"], json!([rows[0]["trace"][0]]));
    assert!(rows[2].get("notices").is_none());
    p.write("bundle.json", &rows[2]["bundle"].to_string());
    let out = p.run(&["--replay-bundle", "bundle.json", "--verify-files"], true);
    assert!(out.stderr.is_empty());
    let replay: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(replay["reproduced"], true);
    assert_eq!(replay["diagnostic"], rows[2]["diagnostic"]);
    assert!(replay.get("notices").is_none());
}

#[test]
fn inventory_and_both_v1_writers_preserve_exact_wide_parameter_values() {
    let p = Fixture::new("wide");
    p.write(
        "Demo.xum",
        "module Demo[N: pos = 8](in d: uint[8], out q: uint[8])
@verified(N == 1) { drive q = d }",
    );
    // One-shot inventory does not elaborate any specialization.
    let inventory = p.run(&["Demo.xum", "--emit", "source-graph"], true);
    assert!(inventory.stderr.is_empty());
    let wide: Value = serde_json::from_str("340282366920938463463374607431768211457").unwrap();
    let req = json!({"version":1,"top":"Demo.xum","params":{"N":wide},
                     "events":"ok.jsonl","emit":["source-graph"]});
    let mut streaming = req.clone();
    streaming["stream_trace"] = json!(true);
    let rows = p.session(&["--session-v1"], &[req, streaming], true);
    for response in rows {
        assert_eq!(response["notices"][0]["parameters"]["N"], wide);
        assert_eq!(
            response["artifacts"]["source-graph"],
            serde_json::from_slice::<Value>(&inventory.stdout).unwrap()
        );
    }
}

#[test]
#[cfg(feature = "llvm-orc")]
fn jit_reuse_keeps_coverage_attached_to_the_request() {
    let p = Fixture::new("jit");
    let req = json!({"version":1,"top":"Demo.xum","params":{"W":9},
                     "sim":"ok.jsonl","engine":"orc"});
    let rows = p.session(&["--session-v1"], &[req.clone(), req], true);
    assert_eq!(rows[1]["plan_reused"], true);
    for response in rows {
        check_notice(&response["notices"][0], "Demo", 9);
        assert_eq!(response["trace"][2]["engine"], "orc");
    }
}
