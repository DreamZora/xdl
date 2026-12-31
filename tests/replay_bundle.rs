//! A captured failure must stand alone, including every selected input.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};

const INPUTS: &[(&str, &str)] = &[
    ("pair.xum", include_str!("../examples/hierarchy/Pair.xum")),
    ("lane.xum", include_str!("../examples/hierarchy/Lane.xum")),
    ("counter.xum", include_str!("../examples/counter/next.xum")),
    ("board.xumt", include_str!("../examples/timing/Pair.xumt")),
    (
        "run.jsonl",
        r#"{"inputs":{"rst":1,"en_a":0,"en_b":0},"expect":{"a":0,"b":0}}
{"inputs":{"rst":0,"en_a":1,"en_b":0},"before":{"a":1,"b":0},"expect":{"a":0,"b":1}}
{"inputs":{"rst":0,"en_a":1,"en_b":1},"expect":{"a":0,"b":0}}
"#,
    ),
];

struct Project(PathBuf);

impl Project {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi-replay-{}-{name}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        fs::create_dir(dir.join("empty")).unwrap();
        Self(dir)
    }

    fn pair(name: &str) -> (Self, Value) {
        let project = Self::new(name);
        for (path, text) in INPUTS {
            fs::write(project.0.join(path), text).unwrap();
        }
        let request = json!({
            "version":1, "capture":true, "seed":9_007_199_254_740_993u64,
            "top":"pair.xum", "libs":["lane.xum","counter.xum"], "params":{"W":3},
            "timing":["board.xumt"], "emit":["ir","sv","v","timing"], "sim":"run.jsonl"
        });
        (project, request)
    }

    fn execute(&self, request: &Value, ok: bool) -> Value {
        let mut child = xumi(&self.0)
            .arg("--session-v1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        writeln!(child.stdin.take().unwrap(), "{request}").unwrap();
        reply(child.wait_with_output().unwrap(), ok)
    }

    fn replay(&self, bundle: &Value, verify: bool, ok: bool) -> Value {
        let path = self.0.join("bundle.json");
        fs::write(&path, serde_json::to_vec_pretty(bundle).unwrap()).unwrap();
        let empty = self.0.join("empty");
        let mut cmd = xumi(if verify { &self.0 } else { &empty });
        cmd.arg("--replay-bundle").arg(path);
        if verify {
            cmd.arg("--verify-files");
        }
        let result = reply(cmd.output().unwrap(), ok);
        if ok {
            assert_eq!(result["reproduced"], true);
            assert_eq!(result["diagnostic"], bundle["diagnostic"]);
        }
        assert!(fs::read_dir(empty).unwrap().next().is_none());
        result
    }
}

impl Drop for Project {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn xumi(dir: &Path) -> Command {
    let mut command = Command::new(env!("CARGO_BIN_EXE_xumi"));
    command.env_clear().current_dir(dir);
    command
}

fn reply(output: Output, ok: bool) -> Value {
    assert_eq!(output.status.code(), Some(i32::from(!ok)), "{output:?}");
    assert!(output.stderr.is_empty(), "{output:?}");
    assert_eq!(output.stdout.iter().filter(|&&b| b == b'\n').count(), 1);
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["ok"], ok, "{result}");
    assert_eq!(result["version"], 1);
    result
}

#[test]
fn standalone_bundle_keeps_the_original_inputs_and_first_bad_phase() {
    let (project, request) = Project::pair("standalone");
    let reply = project.execute(&request, false);
    let diagnostic = &reply["diagnostic"];
    assert_eq!(diagnostic["code"], "E_MISMATCH");
    let event = &diagnostic["event"];
    assert_eq!(event["index"], 2);
    assert_eq!(event["phase"], "before");
    assert_eq!(event["signal"], "a");
    assert_eq!(event["expected"], 1);
    assert_eq!(event["actual"], 0);
    let bundle = &reply["bundle"];
    assert_eq!(bundle["version"], 1);
    assert!(!bundle["compiler"].as_str().unwrap().is_empty());
    assert_eq!(bundle["command"], json!(["xumi", "--session-v1"]));
    assert_eq!(bundle["request"], request);
    assert_eq!(bundle["diagnostic"], *diagnostic);
    let files = bundle["files"].as_array().unwrap();
    assert_eq!(files.len(), INPUTS.len());
    for &(path, text) in INPUTS {
        let entry = files.iter().find(|f| f["path"] == path).unwrap();
        assert_eq!(entry["text"], text);
        let digest: String = Sha256::digest(text)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        assert_eq!(entry["sha256"], digest);
    }
    project.replay(bundle, true, true);
    // Adding a trailing newline preserves the failure but changes the snapshot.
    for &(path, text) in INPUTS {
        let file = project.0.join(path);
        fs::write(&file, format!("{text}\n")).unwrap();
        let stale = project.replay(bundle, true, false);
        assert_eq!(stale["diagnostic"]["code"], "E_STALE", "{path}");
        fs::write(&file, text).unwrap();
    }
    for &(path, _) in INPUTS {
        fs::remove_file(project.0.join(path)).unwrap();
    }
    assert_eq!(
        project.replay(bundle, true, false)["diagnostic"]["code"],
        "E_STALE"
    );
    project.replay(bundle, false, true);
}

#[test]
fn changed_contents_metadata_and_incomplete_inventory_are_rejected() {
    let (project, request) = Project::pair("changed");
    let original = project.execute(&request, false)["bundle"].clone();
    for (key, value) in [
        ("/version", json!(2)),
        ("/compiler", json!("wrong version")),
        ("/command/1", json!("--session")),
        ("/request/seed", json!(10)),
        ("/files/0/text", json!("")),
        ("/files/0/sha256", json!("0".repeat(64))),
        ("/diagnostic/event/index", json!(3)),
        ("/prefix_sha256", json!("")),
        ("/manifest_sha256", json!("")),
        ("/files", json!([])),
    ] {
        let mut changed = original.clone();
        *changed.pointer_mut(key).unwrap() = value;
        let error = project.replay(&changed, false, false);
        assert!(
            matches!(
                error["diagnostic"]["code"].as_str(),
                Some("E_BUNDLE" | "E_STALE")
            ),
            "{key}: {error}"
        );
    }
}

#[test]
fn build_failure_can_be_replayed_but_capture_is_explicit_and_error_only() {
    let (project, mut request) = Project::pair("build");
    request.as_object_mut().unwrap().remove("sim");
    assert!(project.execute(&request, true).get("bundle").is_none());
    request["params"]["W"] = json!(33);
    let failure = project.execute(&request, false);
    assert_eq!(failure["diagnostic"]["code"], "E_CONSTRAINT");
    assert_eq!(failure["bundle"]["diagnostic"], failure["diagnostic"]);
    project.replay(&failure["bundle"], false, true);
    request.as_object_mut().unwrap().remove("capture");
    assert!(project.execute(&request, false).get("bundle").is_none());
    request["capture"] = json!(true);
    fs::remove_file(project.0.join("lane.xum")).unwrap();
    assert!(project.execute(&request, false).get("bundle").is_none());
}

#[test]
fn explicit_clock_replay_preserves_unknown_expectations() {
    let project = Project::new("events");
    fs::write(
        project.0.join("phases.xum"),
        include_str!("../examples/clocks/phases.xum"),
    )
    .unwrap();
    fs::write(
        project.0.join("events.jsonl"),
        r#"{"inputs":{"clk":0,"a":1,"b":0},"expect":{"a_q":null,"b_q":null}}
{"inputs":{"clk":1,"a":1,"b":0},"expect":{"a_q":null,"b_q":null}}
"#,
    )
    .unwrap();
    let result = project.execute(
        &json!({
            "version":1, "top":"phases.xum", "events":"events.jsonl", "capture":true
        }),
        false,
    );
    let event = &result["diagnostic"]["event"];
    assert_eq!(event["kind"], "event");
    assert_eq!(event["index"], 2);
    assert_eq!(event.get("expected"), Some(&Value::Null));
    assert_eq!(event["actual"], 1);
    assert_eq!(result["bundle"]["diagnostic"], result["diagnostic"]);
    project.replay(&result["bundle"], false, true);
}
