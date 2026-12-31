//! Logical imports use only the bindings and roots supplied by each caller.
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
const MATH: &str = r#"library Arithmetic { export Buffer from "Buffer.xum" }"#;
const PRIMS: &str = r#"library Logic { export Leaf from "Leaf.xum" }"#;
const CLI: &[&str] = &[
    "design/Top.xum",
    "--lib",
    "Forward.xum",
    "--library",
    "common.math=math/entry.xum",
    "--library",
    "logic.prims=a/entry.xum",
];

struct Fixture(PathBuf);

impl Fixture {
    fn new(label: &str) -> Self {
        let path =
            std::env::temp_dir().join(format!("xumi-logical-{}-{label}", std::process::id()));
        fs::create_dir(&path).unwrap();
        let p = Self(path);
        for (name, data) in [
            ("design/Top.xum", TOP),
            ("Forward.xum", LEGACY),
            ("math/entry.xum", MATH),
            ("math/Buffer.xum", BUFFER),
            ("a/entry.xum", PRIMS),
            ("a/Leaf.xum", LEAF),
            ("b/entry.xum", PRIMS),
            ("b/Leaf.xum", &LEAF.replace("= d", "= !d")),
            ("run.jsonl", r#"{"inputs":{"d":1}}"#),
        ] {
            let dest = p.0.join(name);
            fs::create_dir_all(dest.parent().unwrap()).unwrap();
            fs::write(dest, data).unwrap();
        }
        p
    }

    fn cmd(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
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
    json!({"version":1, "top":"design/Top.xum","libs":["Forward.xum"],"sim":"run.jsonl",
           "libraries":{"common.math":"math/entry.xum","logic.prims":"a/entry.xum","unused":"absent.xum"},
           "emit":["ir","sv","map","sources"]})
}

#[test]
fn explicit_bindings_are_per_request_and_transitive() {
    let p = Fixture::new("switch");
    let a = request();
    let mut b = request();
    b["libraries"]["logic.prims"] = json!(p.0.join("b/entry.xum"));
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
        "math/Buffer.xum"
    );
    assert_eq!(replies[2]["artifacts"], p.session(&[b])[0]["artifacts"]);
    assert_eq!(replies[0]["artifacts"], replies[4]["artifacts"]);
    for target in ["ir", "sv", "map", "sources"] {
        assert_eq!(replies[0]["artifacts"][target], p.emit(target));
    }
    let inventory = p.emit("sources");
    assert_eq!(inventory["files"].as_array().unwrap().len(), 6);
    let edges = inventory["bindings"].as_array().unwrap();
    assert_eq!(edges.len(), 2);
    for (key, local, declaration, path) in [
        ("common.math", "M", "Arithmetic", "math/entry.xum"),
        ("logic.prims", "prims", "Logic", "a/entry.xum"),
    ] {
        let edge = edges.iter().find(|edge| edge["key"] == key).unwrap();
        assert_eq!(edge["local"], local);
        assert_eq!(edge["library"], declaration);
        assert_eq!(edge["path"], path);
    }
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
    modified["request"]["libraries"]["logic.prims"] = json!("b/entry.xum");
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
    assert_eq!(absent["diagnostic"]["primary"]["file"], "a/entry.xum");
    assert_eq!(absent["diagnostic"]["secondary"]["file"], "math/Buffer.xum");
    q["overlays"] = json!({(p.0.join("a/entry.xum").to_str().unwrap()):PRIMS,
                        (p.0.join("a/Leaf.xum").to_str().unwrap()):LEAF});
    let reply = p.session(&[q]).pop().unwrap();
    assert_eq!(reply["trace"][0]["after"]["y"], 1, "{reply}");
}

#[test]
fn duplicate_keys_and_invalid_bindings_fail_before_loading() {
    let p = Fixture::new("invalid");
    for invalid in [
        "no_equals",
        "=A.xum",
        "bad..key=A.xum",
        "x.0=D.xum",
        "é=A.xum",
        "x=",
        "x=.xum",
        "x=entry.sv",
        "common.math=second.xum",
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
        r#"{"bad.":"a.xum"}"#,
        r#"{"key":1}"#,
        r#"{"key":"x.txt"}"#,
        r#"{"k":"one.xum","k":"two.xum"}"#,
    ] {
        let line = format!(r#"{{"version":1,"top":"missing","libraries":{libraries}}}"#);
        let out = p.run(&["--session-v1"], &line);
        let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(reply["diagnostic"]["code"], "E_REQUEST", "{reply}");
    }
}

#[test]
fn output_does_not_overwrite_mapped_entries_or_their_dependencies() {
    let p = Fixture::new("protect");
    let add = [
        "--library",
        "other=ghost/../b/entry.xum",
        "--library",
        "missing=absent.xum",
    ];
    #[cfg(unix)]
    fs::hard_link(p.0.join("b/entry.xum"), p.0.join("hardlink.xum")).unwrap();
    for target in ["sources", "sv"] {
        let run = |dest: &str| {
            p.cmd()
                .args(CLI)
                .args(add)
                .args(["--emit", target, "-o", dest])
                .output()
                .unwrap()
        };
        for name in [
            "math/entry.xum",
            "a/entry.xum",
            "a/Leaf.xum",
            "./b/entry.xum",
            #[cfg(unix)]
            "hardlink.xum",
        ] {
            let before = fs::read(p.0.join(name)).unwrap();
            let out = run(name);
            assert!(!out.status.success(), "{target} to {name}");
            assert!(String::from_utf8(out.stderr)
                .unwrap()
                .contains("overwrite input"));
            assert_eq!(fs::read(p.0.join(name)).unwrap(), before);
        }
        assert!(!run("absent.xum").status.success());
        assert!(!p.0.join("absent.xum").exists());
        // A missing, unused binding must not block an unrelated overwrite.
        fs::write(p.0.join("result"), "").unwrap();
        let out = run("result");
        assert!(out.status.success(), "{out:?}");
        assert!(!fs::read(p.0.join("result")).unwrap().is_empty());
    }
}

#[test]
fn mapped_inputs_cannot_double_as_data_files() {
    let p = Fixture::new("roles");
    let mut sim = request();
    sim["sim"] = json!("a/entry.xum");
    let mut timing = request();
    timing["timing"] = json!(["./math/entry.xum"]);
    let mut image = request();
    image["images"] = json!({"ROM":"a/Leaf.xum"});
    for reply in p.session(&[sim, timing, image]) {
        assert_eq!(reply["diagnostic"]["code"], "E_REQUEST", "{reply}");
        assert!(reply["diagnostic"]["message"]
            .as_str()
            .unwrap()
            .contains("aliases"));
    }
    let out = p
        .cmd()
        .args(CLI)
        .args(["--image", "ROM=./math/entry.xum"])
        .output()
        .unwrap();
    assert!(!out.status.success());
    assert!(String::from_utf8(out.stderr).unwrap().contains("E_IMAGE"));
}

#[test]
fn a_matching_path_on_disk_does_not_substitute_for_a_binding() {
    let p = Fixture::new("search");
    for dir in ["common", "design/common"] {
        let dir = p.0.join(dir);
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("math.xum"), MATH).unwrap();
        fs::write(dir.join("Buffer.xum"), BUFFER).unwrap();
    }
    for target in ["sources", "ir"] {
        let out = p
            .cmd()
            .args(&CLI[..3])
            .args(&CLI[5..])
            .args(["--emit", target])
            .output()
            .unwrap();
        assert!(!out.status.success(), "{out:?}");
        let msg = String::from_utf8(out.stderr).unwrap();
        assert!(
            msg.contains("common.math") && msg.contains("design/Top.xum"),
            "{msg}"
        );
    }
}

#[test]
fn an_unbound_key_is_a_replayable_import_error_even_without_any_live_inputs() {
    let p = Fixture::new("unbound");
    let mut q = request();
    q["capture"] = json!(true);
    q["libraries"]
        .as_object_mut()
        .unwrap()
        .remove("logic.prims");
    let reply = p.session(&[q]).pop().unwrap();
    assert_eq!(reply["diagnostic"]["code"], "E_IMPORT", "{reply}");
    let bundle = &reply["bundle"];
    assert_eq!(bundle["files"].as_array().unwrap().len(), 5);
    for row in bundle["files"].as_array().unwrap() {
        fs::remove_file(p.0.join(row["path"].as_str().unwrap())).unwrap();
    }
    let reproduced = p.replay(bundle, false);
    assert_eq!(reproduced["reproduced"], true, "{reproduced}");
    assert_eq!(reproduced["diagnostic"], reply["diagnostic"]);
}

#[test]
fn verifying_saved_maps_distinguishes_two_byte_identical_libraries() {
    let p = Fixture::new("map");
    fs::write(p.0.join("b/Leaf.xum"), LEAF).unwrap();
    let verify = |binding: &str| {
        p.cmd()
            .args(&CLI[..CLI.len() - 1])
            .args([binding, "--verify-map", "map.json"])
            .output()
            .unwrap()
    };
    fs::write(p.0.join("map.json"), p.emit("map").to_string()).unwrap();
    let old = verify("logic.prims=a/entry.xum");
    assert!(old.status.success(), "{old:?}");
    let stale = verify("logic.prims=b/entry.xum");
    assert!(!stale.status.success(), "{stale:?}");
    assert!(String::from_utf8(stale.stderr)
        .unwrap()
        .contains("E_STALE_MAP"));
}

fn roots_fixture(label: &str) -> (Fixture, Value) {
    let p = Fixture::new(label);
    for (file, text) in [
        ("src/common/math.xum", MATH),
        ("src/common/Buffer.xum", BUFFER),
        ("src/logic/prims.xum", PRIMS),
        ("src/logic/Leaf.xum", LEAF),
    ] {
        let path = p.0.join(file);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }
    let mut req = request();
    req.as_object_mut().unwrap().remove("libraries");
    req["library_roots"] = json!(["src", "overlay"]);
    (p, req)
}

#[test]
fn root_selection_is_per_request_and_includes_unsaved_candidates() {
    let (p, req) = roots_fixture("root-overlay");
    let mut conflict = req.clone();
    conflict["overlays"] = json!({
        (p.0.join("overlay/logic/prims.xum").to_str().unwrap()):PRIMS,
        (p.0.join("overlay/logic/Leaf.xum").to_str().unwrap()):LEAF.replace("= d","= !d")
    });
    let mut inverted = conflict.clone();
    inverted["libraries"] = json!({"logic.prims":"overlay/logic/prims.xum"});
    let mut unsaved = conflict.clone();
    unsaved["libraries"] = json!({"common.math":"src/common/math.xum"});
    unsaved["library_roots"] = json!(["overlay"]);
    let mut reverse = req.clone();
    reverse["library_roots"] = json!(["overlay", "./src", "src"]);
    let replies = p.session(&[
        req.clone(),
        conflict,
        reverse,
        inverted,
        unsaved.clone(),
        req.clone(),
    ]);
    let d = &replies[1]["diagnostic"];
    assert_eq!(d["code"], "E_LIBRARY", "{d}");
    assert_eq!(d["primary"]["file"], "src/common/Buffer.xum");
    for path in ["src/logic/prims.xum", "overlay/logic/prims.xum"] {
        assert!(d["message"].as_str().unwrap().contains(path));
    }
    for (i, y) in [(0, 1), (2, 1), (3, 0), (4, 0), (5, 1)] {
        assert_eq!(replies[i]["trace"][0]["after"]["y"], y, "{i}");
    }
    assert_eq!(replies[2]["rebuilt"], json!([]));
    assert_eq!(replies[4]["rebuilt"], json!([]));
    for (i, q) in [(4, unsaved), (5, req)] {
        assert_eq!(replies[i]["artifacts"], p.session(&[q])[0]["artifacts"]);
    }
    assert_eq!(replies[0]["artifacts"], replies[2]["artifacts"]);
    assert_eq!(replies[0]["artifacts"], replies[5]["artifacts"]);
    let cli = p
        .cmd()
        .args(&CLI[..3])
        .args(["--library-root", "src", "--emit", "sources"])
        .output()
        .unwrap();
    assert!(cli.status.success());
    assert_eq!(
        replies[0]["artifacts"]["sources"],
        serde_json::from_slice::<Value>(&cli.stdout).unwrap()
    );
}

#[test]
fn replay_checks_negative_dependencies_only_when_asked() {
    let (p, mut req) = roots_fixture("root-bundle");
    fs::write(
        p.0.join("run.jsonl"),
        r#"{"inputs":{"d":1},"expect":{"y":0}}"#,
    )
    .unwrap();
    req["capture"] = json!(true);
    req["stream_trace"] = json!(true);
    let snapshot = || p.session(std::slice::from_ref(&req)).pop().unwrap();
    let mismatch = snapshot();
    assert_eq!(mismatch["diagnostic"]["code"], "E_MISMATCH", "{mismatch}");
    let saved = &mismatch["bundle"];
    assert_eq!(saved["request"], req);
    assert_eq!(saved["library_candidates"].as_array().unwrap().len(), 4);
    assert_eq!(p.replay(saved, true)["reproduced"], true);
    let mut tampered = saved.clone();
    tampered["library_candidates"][0][1] = json!(true);
    assert_eq!(p.replay(&tampered, false)["diagnostic"]["code"], "E_BUNDLE");
    let extra = p.0.join("overlay/logic/prims.xum");
    fs::create_dir_all(extra.parent().unwrap()).unwrap();
    fs::write(&extra, PRIMS).unwrap();
    assert_eq!(p.replay(saved, false)["reproduced"], true);
    assert_eq!(p.replay(saved, true)["diagnostic"]["code"], "E_STALE");
    let ambiguity = snapshot();
    assert_eq!(ambiguity["diagnostic"]["code"], "E_LIBRARY");
    assert_eq!(p.replay(&ambiguity["bundle"], true)["reproduced"], true);
    fs::remove_file(extra).unwrap();
    assert_eq!(p.replay(saved, true)["reproduced"], true);
    assert_eq!(
        p.replay(&ambiguity["bundle"], true)["diagnostic"]["code"],
        "E_STALE"
    );
    fs::remove_dir_all(p.0.join("src/logic")).unwrap();
    let missing = snapshot();
    assert_eq!(missing["diagnostic"]["code"], "E_IMPORT");
    assert_eq!(
        missing["diagnostic"]["primary"]["file"],
        "src/common/Buffer.xum"
    );
    for file in saved["files"].as_array().unwrap() {
        let _ = fs::remove_file(p.0.join(file["path"].as_str().unwrap()));
    }
    for reply in [mismatch, ambiguity, missing] {
        let replay = p.replay(&reply["bundle"], false);
        assert_eq!(replay["reproduced"], true, "{replay}");
        assert_eq!(replay["diagnostic"], reply["diagnostic"]);
    }
}

#[test]
fn bad_source_root_requests_do_not_inherit_an_earlier_binding() {
    let (p, req) = roots_fixture("bad-roots");
    let mut requests = vec![req.clone()];
    for invalid in [
        json!([""]),
        json!(["-"]),
        json!(["a\nb"]),
        json!("src"),
        json!(null),
    ] {
        let mut bad = req.clone();
        bad["library_roots"] = invalid;
        requests.push(bad);
    }
    let mut empty = req;
    empty["library_roots"] = json!([]);
    requests.push(empty);
    let replies = p.session(&requests);
    assert_eq!(replies[0]["ok"], true);
    for reply in &replies[1..6] {
        assert_eq!(reply["diagnostic"]["code"], "E_REQUEST", "{reply}");
    }
    assert_eq!(replies[6]["diagnostic"]["code"], "E_IMPORT");
}

#[test]
fn overlapping_roots_share_each_probe_in_capture_and_replay() {
    let (p, mut req) = roots_fixture("overlapping-roots");
    fs::write(
        p.0.join("design/Top.xum"),
        TOP.replace("module Top", "import math as N\nmodule Top"),
    )
    .unwrap();
    req["capture"] = json!(true);
    // src/common/math.xum is the same candidate for common.math under
    // src and for math under src/common. It cannot have two identities.
    req["library_roots"] = json!(["src", "src/common"]);
    let error = &p.session(&[req])[0];
    assert_eq!(error["diagnostic"]["code"], "E_LIBRARY", "{error}");
    for verify in [false, true] {
        let replay = p.replay(&error["bundle"], verify);
        assert_eq!(replay["reproduced"], true, "{replay}");
        assert_eq!(replay["diagnostic"], error["diagnostic"]);
    }
}
