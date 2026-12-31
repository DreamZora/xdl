//! V1 discovers imports on every request, including in-memory editor inputs.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

const TOP: &str = r#"import Blocks from "lib/blocks.xum"
module Top(in d: bit, out y: bit) {
    inst x = Blocks.Buffer(d = d)
    drive y = x.y
}"#;
const LIB: &str = r#"library Blocks {
    export Buffer from "Buffer.xum"
    private Leaf from "Leaf.xum"
}"#;
const BUFFER: &str = "module Buffer(in d: bit, out y: bit) {
    inst leaf = Leaf(d = d)
    drive y = leaf.y
}";
const LEAF: &str = "module Leaf(in d: bit, out y: bit) { drive y = d }";
const RUN: &str = r#"{"inputs":{"d":1}}"#;

struct Fixture(PathBuf);

impl Fixture {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi-imports-{}-{name}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        fs::create_dir(dir.join("lib")).unwrap();
        for (file, text) in [
            ("Top.xum", TOP),
            ("lib/blocks.xum", LIB),
            ("lib/Buffer.xum", BUFFER),
            ("lib/Leaf.xum", LEAF),
            ("run.jsonl", RUN),
        ] {
            fs::write(dir.join(file), text).unwrap();
        }
        Self(dir)
    }

    fn path(&self, name: &str) -> String {
        self.0.join(name).to_str().unwrap().to_string()
    }

    fn command(&self) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_xumi"));
        command.env_clear().current_dir(&self.0);
        command
    }

    fn send(&self, lines: &[Value]) -> Vec<Value> {
        let mut proc = self
            .command()
            .arg("--session-v1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let mut input = proc.stdin.take().unwrap();
        for line in lines {
            writeln!(input, "{line}").unwrap();
        }
        drop(input);
        let output = proc.wait_with_output().unwrap();
        assert!(output.stderr.is_empty(), "{output:?}");
        let replies: Vec<Value> = serde_json::Deserializer::from_slice(&output.stdout)
            .into_iter()
            .map(Result::unwrap)
            .collect();
        assert_eq!(replies.len(), lines.len());
        assert_eq!(
            output.status.success(),
            replies.iter().all(|r| r["ok"] == true)
        );
        replies
    }

    fn replay(&self, bundle: &Value, verify: bool) -> Value {
        fs::write(self.0.join("bundle"), bundle.to_string()).unwrap();
        let mut cmd = self.command();
        cmd.args(["--replay-bundle", "bundle"]);
        if verify {
            cmd.arg("--verify-files");
        }
        let output = cmd.output().unwrap();
        assert!(output.stderr.is_empty(), "{output:?}");
        let result: Value = serde_json::from_slice(&output.stdout).unwrap();
        assert_eq!(output.status.success(), result["ok"] == true);
        result
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn imports_and_editor_inputs_are_request_local_and_restore_the_original_design() {
    let p = Fixture::new("overlay");
    let request = json!({"version":1,"top":"Top.xum","emit":["ir"],"sim":"run.jsonl"});
    let mut edit = request.clone();
    edit["overlays"] = json!({
        (p.path("lib/Leaf.xum")): LEAF.replace("= d", "= !d"),
        (p.path("unrelated.xum")): "invalid",
        (p.path("run.jsonl")): "not a simulation vector"
    });
    let replies = p.send(&[request.clone(), edit.clone(), edit, request]);
    for (i, reply) in replies.iter().enumerate() {
        assert_eq!(reply["ok"], true, "{reply}");
        assert_eq!(
            reply["artifacts"]["ir"]["definitions"]
                .as_object()
                .unwrap()
                .len(),
            3
        );
        assert_eq!(
            reply["trace"][0]["after"]["y"],
            if i == 0 || i == 3 { 1 } else { 0 }
        );
    }
    assert_eq!(replies[0]["artifacts"], replies[3]["artifacts"]);
    assert_eq!(replies[2]["rebuilt"], json!([]));
    assert_eq!(fs::read_to_string(p.path("lib/Leaf.xum")).unwrap(), LEAF);
}

#[test]
fn missing_sources_can_live_in_editor_memory_but_not_in_a_capture() {
    let p = Fixture::new("missing");
    for name in ["Top.xum", "lib/blocks.xum", "lib/Leaf.xum"] {
        fs::remove_file(p.path(name)).unwrap();
    }
    let request = json!({"version":1,"top":"Top.xum","sim":"run.jsonl","overlays":{
        (p.path("Top.xum")):TOP, (p.path("lib/blocks.xum")):LIB, (p.path("lib/Leaf.xum")):LEAF
    }});
    let mut capture = request.clone();
    capture["capture"] = json!(true);
    let results = p.send(&[request, capture, json!({"version":1,"top":"Top.xum"})]);
    assert_eq!(results[0]["trace"][0]["after"]["y"], 1, "{results:?}");
    assert_eq!(results[1]["diagnostic"]["code"], "E_REQUEST");
    assert!(results[1].get("bundle").is_none());
    assert_eq!(results[2]["diagnostic"]["code"], "E_IO");
}

fn update_manifest_digest(bundle: &mut Value) {
    // Test the dependency closure separately from detecting damaged metadata.
    let inventory: Vec<_> = bundle["files"]
        .as_array()
        .unwrap()
        .iter()
        .map(|f| (&f["path"], &f["sha256"]))
        .collect();
    let bytes = serde_json::to_vec(&(&bundle["request"], inventory)).unwrap();
    bundle["manifest_sha256"] = json!(Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect::<String>());
}

#[test]
fn replay_requires_exactly_the_transitive_inputs_and_verifies_live_files_only_on_request() {
    let p = Fixture::new("replay");
    fs::write(
        p.path("run.jsonl"),
        format!("{RUN}\n{{\"inputs\":{{\"d\":0}},\"expect\":{{\"y\":1}}}}"),
    )
    .unwrap();
    let request =
        json!({"version":1,"top":"Top.xum","sim":"run.jsonl","stream_trace":true,"capture":true});
    let reply = p.send(&[request]).pop().unwrap();
    assert_eq!(reply["diagnostic"]["code"], "E_MISMATCH", "{reply}");
    let bundle = &reply["bundle"];
    assert_eq!(bundle["files"].as_array().unwrap().len(), 5);
    assert_eq!(p.replay(bundle, true)["reproduced"], true);
    for path in ["lib/Leaf.xum", "lib/blocks.xum"] {
        let text = fs::read(p.path(path)).unwrap();
        fs::write(p.path(path), "changed").unwrap();
        assert_eq!(p.replay(bundle, true)["diagnostic"]["code"], "E_STALE");
        fs::write(p.path(path), text).unwrap();
    }
    fs::remove_dir_all(p.path("lib")).unwrap();
    fs::remove_file(p.path("Top.xum")).unwrap();
    fs::remove_file(p.path("run.jsonl")).unwrap();
    assert_eq!(p.replay(bundle, false)["reproduced"], true);
    assert_eq!(p.replay(bundle, true)["diagnostic"]["code"], "E_STALE");
    for extra in [false, true] {
        let mut modified = bundle.clone();
        let files = modified["files"].as_array_mut().unwrap();
        if extra {
            let mut unrelated = files[0].clone();
            unrelated["path"] = json!("unused.xum");
            files.push(unrelated);
        } else {
            files.retain(|f| f["path"] != "lib/Leaf.xum");
        }
        update_manifest_digest(&mut modified);
        assert_eq!(p.replay(&modified, false)["diagnostic"]["code"], "E_BUNDLE");
    }
}

#[test]
fn invalid_editor_buffers_are_rejected_and_never_become_data_files() {
    let p = Fixture::new("invalid-overlay");
    let buffers = [
        Value::Null,
        json!([]),
        json!({"Top.xum":TOP}),
        json!({"":TOP}),
        json!({(p.path("Top.xum")):true}),
        json!({(p.path("lib/Leaf.xum")): LEAF, (p.path("lib/./Leaf.xum")): LEAF}),
    ];
    for input in buffers {
        let request = json!({"version":1,"top":"Top.xum","overlays":input});
        let reply = p.send(&[request]).pop().unwrap();
        assert_eq!(reply["diagnostic"]["code"], "E_REQUEST", "{reply}");
    }
    let mut requests = vec![];
    for (key, value) in [
        ("images", json!({"ROM":"file"})),
        ("timing", json!(["file"])),
        ("events", json!("file")),
    ] {
        requests.push(
            json!({"version":1, "top":"Top.xum", key:value, "overlays":{(p.path("file")):"draft"}}),
        );
    }
    for (reply, code) in p
        .send(&requests)
        .iter()
        .zip(["E_IO", "E_TIMING_FILE", "E_IO"])
    {
        assert_eq!(reply["diagnostic"]["code"], code, "{reply}");
        assert_eq!(reply["diagnostic"]["primary"]["file"], "file");
    }
}

#[test]
fn replayable_header_errors_and_missing_imports_are_distinct() {
    let p = Fixture::new("header");
    let request = json!({"version":1,"top":"Top.xum","capture":true});
    fs::remove_file(p.path("lib/Leaf.xum")).unwrap();
    let missing = p.send(std::slice::from_ref(&request)).pop().unwrap();
    assert_eq!(missing["diagnostic"]["code"], "E_IO", "{missing}");
    assert_eq!(missing["diagnostic"]["primary"]["file"], "lib/Leaf.xum");
    assert_eq!(
        missing["diagnostic"]["secondary"],
        json!({
            "file": "lib/blocks.xum", "line": 3, "column": 23, "end_column": 33
        })
    );
    assert!(missing.get("bundle").is_none());
    fs::remove_file(p.path("lib/blocks.xum")).unwrap();
    let missing = p.send(std::slice::from_ref(&request)).pop().unwrap();
    assert_eq!(missing["diagnostic"]["code"], "E_IO");
    assert_eq!(missing["diagnostic"]["primary"]["file"], "lib/blocks.xum");
    assert_eq!(
        missing["diagnostic"]["secondary"],
        json!({
            "file": "Top.xum", "line": 1, "column": 20, "end_column": 36
        })
    );
    fs::write(p.path("lib/blocks.xum"), "library Blocks {}").unwrap();
    let bad = p.send(&[request]).pop().unwrap();
    assert_eq!(bad["diagnostic"]["code"], "E_LIBRARY", "{bad}");
    assert_eq!(bad["diagnostic"]["primary"]["file"], "lib/blocks.xum");
    fs::remove_dir_all(p.path("lib")).unwrap();
    assert_eq!(p.replay(&bad["bundle"], false)["reproduced"], true);
}

#[test]
fn source_paths_cannot_double_as_timing_images_or_stimuli() {
    let p = Fixture::new("collision");
    for path in ["lib/blocks.xum", "./lib/Buffer.xum", "lib/Leaf.xum"] {
        let requests = [
            json!({"version":1,"top":"Top.xum","timing":[path]}),
            json!({"version":1,"top":"Top.xum","images":{"ROM":path}}),
            json!({"version":1,"top":"Top.xum","sim":path}),
            json!({"version":1,"top":"Top.xum","events":path}),
        ];
        for reply in p.send(&requests) {
            assert_eq!(reply["diagnostic"]["code"], "E_REQUEST", "{reply}");
        }
    }
}

#[cfg(unix)]
#[test]
fn verify_rechecks_hard_links_for_imported_sources() {
    let p = Fixture::new("alias");
    fs::write(p.path("run.jsonl"), LEAF).unwrap();
    let request = json!({"version":1,"top":"Top.xum","capture":true,"sim":"run.jsonl"});
    let reply = p.send(std::slice::from_ref(&request)).pop().unwrap();
    let bundle = &reply["bundle"];
    assert_eq!(p.replay(bundle, true)["reproduced"], true, "{reply}");
    fs::remove_file(p.path("run.jsonl")).unwrap();
    fs::hard_link(p.path("lib/Leaf.xum"), p.path("run.jsonl")).unwrap();
    assert_eq!(p.replay(bundle, true)["diagnostic"]["code"], "E_STALE");
    assert_eq!(p.replay(bundle, false)["reproduced"], true);
    assert_eq!(p.send(&[request])[0]["diagnostic"]["code"], "E_REQUEST");
}

#[test]
fn relative_inputs_above_the_working_directory_still_find_absolute_overlays() {
    let p = Fixture::new("parent");
    let top = format!("../{}/Top.xum", p.0.file_name().unwrap().to_str().unwrap());
    let edit = json!({"version":1,"top":top,"sim":"run.jsonl","overlays":{
        (p.path("lib/Leaf.xum")):LEAF.replace("= d", "= !d")
    }});
    let reply = p.send(&[edit]).pop().unwrap();
    assert_eq!(reply["trace"][0]["after"]["y"], 0, "{reply}");
}

#[test]
fn verification_applies_the_same_path_checks_as_capture_to_a_legacy_request() {
    // Legacy V1 does not stat explicit source and simulation paths against
    // each other. A malformed vector must reproduce with unchanged files.
    let p = Fixture::new("legacy");
    let request = json!({"version":1,"top":"lib/Leaf.xum","sim":"./lib/Leaf.xum","capture":true});
    let reply = p.send(&[request]).pop().unwrap();
    assert_eq!(reply["diagnostic"]["code"], "E_VECTOR", "{reply}");
    assert_eq!(p.replay(&reply["bundle"], true)["reproduced"], true);
}

#[test]
fn unused_import_still_needs_a_graph_and_has_one_ir_shape() {
    let p = Fixture::new("unused");
    let text = "// module documentation\nimport Blocks from \"lib/blocks.xum\"\nmodule Top(in d:bit, out y:bit) { drive y=d }";
    fs::write(p.0.join("Top.xum"), text).unwrap();
    let cli = p
        .command()
        .args(["Top.xum", "--emit", "ir"])
        .output()
        .unwrap();
    assert!(cli.status.success());
    let replies = p.send(&[json!({"version":1,"top":"Top.xum","emit":["ir"]})]);
    let ir: Value = serde_json::from_slice(&cli.stdout).unwrap();
    assert_eq!(ir, replies[0]["artifacts"]["ir"]);
    assert_eq!(ir["definitions"].as_object().unwrap().len(), 1);
    let err = xumi::compile("Top.xum", text, &Default::default()).unwrap_err();
    assert_eq!((err.code, err.at.line), ("E_IMPORT", 2));
}

#[cfg(unix)]
#[test]
fn a_private_member_cannot_be_loaded_as_a_global_through_a_hard_link() {
    let p = Fixture::new("private-alias");
    fs::write(p.path("Top.xum"), TOP.replace("Blocks.Buffer", "Leaf")).unwrap();
    fs::write(p.path("Public.xum"), LEAF).unwrap();
    fs::write(
        p.path("run.jsonl"),
        r#"{"inputs":{"d":1},"expect":{"y":0}}"#,
    )
    .unwrap();
    // An independent global copy with the same name and bytes is legal.
    let request = json!({"version":1,"top":"Top.xum","libs":["Public.xum"],
                         "capture":true,"sim":"run.jsonl"});
    let original = p.send(std::slice::from_ref(&request)).pop().unwrap();
    assert_eq!(original["diagnostic"]["code"], "E_MISMATCH", "{original}");
    let bundle = &original["bundle"];
    assert_eq!(p.replay(bundle, true)["reproduced"], true);

    fs::remove_file(p.path("Public.xum")).unwrap();
    fs::hard_link(p.path("lib/Leaf.xum"), p.path("Public.xum")).unwrap();
    assert_eq!(p.replay(bundle, false)["reproduced"], true);
    assert_eq!(p.replay(bundle, true)["diagnostic"]["code"], "E_STALE");
    let mut explicit = request.clone();
    explicit["libs"] = json!([
        "Public.xum",
        "lib/blocks.xum",
        "lib/Buffer.xum",
        "lib/Leaf.xum"
    ]);
    for reply in p.send(&[request, explicit]) {
        assert_eq!(reply["diagnostic"]["code"], "E_REQUEST", "{reply}");
        assert!(reply.get("bundle").is_none());
        let message = reply["diagnostic"]["message"].as_str().unwrap();
        assert!(message.contains("lib/Leaf.xum") && message.contains("Public.xum"));
    }
    for target in ["ir", "sources"] {
        let result = p
            .command()
            .args(["Top.xum", "--lib", "Public.xum", "--emit", target])
            .output()
            .unwrap();
        assert!(!result.status.success() && result.stdout.is_empty());
        let message = String::from_utf8(result.stderr).unwrap();
        for required in ["E_LIBRARY", "Public.xum", "lib/Leaf.xum"] {
            assert!(message.contains(required), "{message}");
        }
    }

    // The legacy no-import path still reports a duplicate global module.
    let duplicate = p
        .command()
        .args(["lib/Leaf.xum", "--lib", "Public.xum"])
        .output()
        .unwrap();
    assert!(String::from_utf8(duplicate.stderr)
        .unwrap()
        .contains("E_MODULE"));
}

#[cfg(unix)]
#[test]
fn a_second_library_cannot_reexport_a_private_member_via_symlink() {
    let p = Fixture::new("library-alias");
    fs::write(
        p.path("Top.xum"),
        format!(
            "import More from \"More.xum\"\n{}",
            TOP.replace("Blocks.Buffer", "More.Leaf")
        ),
    )
    .unwrap();
    fs::write(
        p.path("More.xum"),
        r#"library More { export Leaf from "Other.xum" }"#,
    )
    .unwrap();
    std::os::unix::fs::symlink("lib/Leaf.xum", p.path("Other.xum")).unwrap();
    let reply = p
        .send(&[json!({"version":1,"top":"Top.xum"})])
        .pop()
        .unwrap();
    assert_eq!(reply["diagnostic"]["code"], "E_REQUEST", "{reply}");
    let out = p
        .command()
        .args(["Top.xum", "--emit", "sources"])
        .output()
        .unwrap();
    assert!(!out.status.success() && out.stdout.is_empty());
    assert!(String::from_utf8(out.stderr).unwrap().contains("E_LIBRARY"));
}
