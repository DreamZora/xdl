//! Exercise the public JSONL interface while changing actual inputs on disk.
use serde_json::{json, Value};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

struct Work(PathBuf);

impl Work {
    fn copy(name: &str, root: &str, inputs: &[&str]) -> Self {
        let path = std::env::temp_dir().join(format!("xumi-review-{name}-{}", std::process::id()));
        fs::create_dir(&path).unwrap();
        for file in inputs {
            fs::copy(Path::new(root).join(file), path.join(file)).unwrap();
        }
        Self(path)
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn session(cwd: &Path, exercise: impl FnOnce(&mut dyn FnMut(&Value) -> Value)) {
    let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(cwd)
        .arg("--session-v1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();
    let mut failed = false;
    exercise(&mut |q| {
        writeln!(child.stdin.as_mut().unwrap(), "{q}").unwrap();
        let reply: Value = serde_json::from_str(&lines.next().unwrap().unwrap()).unwrap();
        assert_eq!(reply["version"], 1);
        failed |= reply["ok"] == false;
        reply
    });
    drop(child.stdin.take());
    assert!(lines.next().is_none());
    assert_eq!(child.wait().unwrap().code(), Some(i32::from(failed)));
}

#[test]
fn share_input_but_keep_checks_and_reject_incomplete_edits() {
    let root = Path::new("experiments/stage156hold/hub")
        .canonicalize()
        .unwrap();
    let top = json!({"version":1, "top":"hub.xum",
        "libs":["frame.xum","unframe.xum","bypass.xum"], "review":{"plan":"review.json"}});
    let answers = root.parent().unwrap().join("answers/hub/review/1");
    let mut drafts = json!({});
    for name in ["frame.xum", "unframe.xum"] {
        drafts[root.join(name).to_str().unwrap()] =
            json!(fs::read_to_string(answers.join(name).with_extension("xdl")).unwrap());
    }
    session(&root, |run| {
        let base = run(&top);
        assert_eq!(base["reuse"]["compiler"], false);
        assert_eq!(
            base["reuse"]["inputs"],
            json!({"read":1,"shared":2,"retained":0})
        );
        let mut preview = top.clone();
        preview["overlays"] = drafts;
        assert_eq!(run(&preview)["diagnostic"]["code"], "E_REQUEST");
        preview["review"]["baseline"] = base["snapshot"].clone();
        let fixed = run(&preview);
        assert_eq!(fixed["ok"], true, "{fixed}");
        assert_eq!(fixed["reuse"]["compiler"], true);
        assert_eq!(fixed["reuse"]["draft_from"], "baseline");
        assert_eq!(fixed["reuse"]["base"]["rebuilt"], json!([]));
        assert_eq!(
            fixed["reuse"]["inputs"],
            json!({"read":1,"shared":2,"retained":1})
        );
        let selection = &fixed["review"]["selection"];
        assert_eq!(selection["selected"], json!(["bus", "decoded"]));
        assert_eq!(selection["deferred"], json!(["bypass"]));
        for name in ["bus", "decoded"] {
            assert_eq!(fixed["review"]["tests"][name]["checked"], 6);
        }

        // Overlays replace the entire edit set. The decoder must not leak
        // from the previous successful preview into a one-file request.
        let mut broken = preview.clone();
        broken["overlays"]
            .as_object_mut()
            .unwrap()
            .remove(root.join("unframe.xum").to_str().unwrap());
        let fail = run(&broken);
        assert_eq!(fail["ok"], false);
        assert_eq!(fail["review"]["status"], "rejected");
        let event = &fail["review"]["tests"]["decoded"]["diagnostic"]["event"];
        assert_eq!(event["index"], 2);
        assert_eq!(event["signal"], "left");
        assert_eq!(
            (event["expected"].as_u64(), event["actual"].as_u64()),
            (Some(2), Some(1))
        );
        broken["overlays"][root.join("frame.xum").to_str().unwrap()] = json!("module frame(");
        assert_eq!(run(&broken)["diagnostic"]["code"], "E_SYNTAX");

        let mut ordinary = top.clone();
        ordinary.as_object_mut().unwrap().remove("review");
        assert_eq!(run(&ordinary)["ok"], true);
        preview["review"]["full"] = json!(true);
        let repaired = run(&preview);
        assert_eq!(repaired["review"]["status"], "checked");
        assert_eq!(repaired["reuse"]["draft_from"], "previous_preview");
        assert_eq!(repaired["review"]["edit"]["rebuilt"], json!([]));
        assert_eq!(repaired["review"]["tests"]["bypass"]["checked"], 6);
        assert_eq!(repaired["review"]["diff"], fixed["review"]["diff"]);
        assert_eq!(run(&top)["review"], base["review"]);
        assert_eq!(run(&preview)["reuse"]["draft_from"], "baseline");
    });
}

// Preserve byte count and timestamp so a metadata-only cache would be wrong.
fn rewrite(path: &Path, from: &str, to: &str) {
    assert_eq!(from.len(), to.len());
    let time = fs::metadata(path).unwrap().modified().unwrap();
    let source = fs::read_to_string(path).unwrap();
    assert!(source.contains(from));
    fs::write(path, source.replacen(from, to, 1)).unwrap();
    fs::File::options()
        .write(true)
        .open(path)
        .unwrap()
        .set_modified(time)
        .unwrap();
}

#[test]
fn modified_deferred_input_contract_and_source_invalidate_baseline() {
    let w = Work::copy(
        "stale",
        "experiments/stage124/ports",
        &[
            "readout.xum",
            "sample_stage.xum",
            "activity.xum",
            "xumi.toml",
        ],
    );
    for file in [
        "review.json",
        "adjustments.jsonl",
        "activity.jsonl",
        "wiring.json",
    ] {
        fs::copy(Path::new("experiments/stage156").join(file), w.0.join(file)).unwrap();
    }
    let request =
        json!({"version":1, "top":"xumi.toml", "review":{"plan":"review.json","path":"left"}});
    session(&w.0, |run| {
        let base = run(&request);
        let mut edit = request.clone();
        edit["review"]["baseline"] = base["snapshot"].clone();
        edit["overlays"] = json!({(w.0.join("sample_stage.xum").to_str().unwrap()):include_str!("../experiments/stage156/add.xum")});
        let good = run(&edit);
        assert_eq!(good["review"]["selection"]["deferred"], json!(["activity"]));
        for (name, from, to, key) in [
            ("activity.jsonl", "\"left\":4", "\"left\":5", "review"),
            ("wiring.json", "first", "other", "review"),
            ("review.json", "14", "13", "review"),
            ("readout.xum", "din = first", "din = other", "sources"),
        ] {
            let path = w.0.join(name);
            rewrite(&path, from, to);
            let failure = run(&edit);
            assert_eq!(failure["diagnostic"]["code"], "E_STALE", "{failure}");
            assert!(failure["diagnostic"]["changed"]
                .as_array()
                .unwrap()
                .iter()
                .any(|k| k == key));
            rewrite(&path, to, from);
            let recovered = run(&edit);
            assert_eq!(recovered["review"]["diff"], good["review"]["diff"]);
            assert_eq!(recovered["review"]["edit"]["rebuilt"], json!([]));
        }
    });
}

#[test]
fn enforce_locks_and_compare_actual_image_contents() {
    let w = Work::copy(
        "rom",
        "examples/storage",
        &["xumi.toml", "xumi.lock", "rom.xum", "rom.hex", "rom.jsonl"],
    );
    fs::write(
        w.0.join("review.json"),
        r#"{"tests":[{"name":"read","events":"rom.jsonl"}]}"#,
    )
    .unwrap();
    let image = w.0.join("rom.hex");
    let lock = w.0.join("xumi.lock");
    session(&w.0, |run| {
        let mut q = json!({"version":1,"top":"xumi.toml","review":{"plan":"review.json"}});
        q["review"]["baseline"] = run(&q)["snapshot"].clone();
        rewrite(&lock, "rom.hex", "raw.hex");
        assert_eq!(run(&q)["diagnostic"]["code"], "E_LOCK");
        rewrite(&lock, "raw.hex", "rom.hex");
        assert_eq!(run(&q)["ok"], true);

        let mut direct = json!({"version":1, "top":"rom.xum", "images":{"CODE":"rom.hex"},
            "review":{"plan":"review.json"}});
        let base = run(&direct);
        assert_eq!(base["reuse"]["reason"], "inputs_changed");
        direct["review"]["baseline"] = base["snapshot"].clone();
        rewrite(&image, "0a", "0b");
        assert_eq!(run(&direct)["diagnostic"]["code"], "E_STALE");
        rewrite(&image, "0b", "0a");
        direct["overlays"] = json!({(w.0.join("rom.xum").to_str().unwrap()):include_str!("../examples/storage/rom.xum")});
        assert_eq!(run(&direct)["review"]["tests"]["read"]["checked"], 5);
    });
}

#[test]
fn reject_malformed_or_mixed_protocols() {
    session(Path::new("."), |run| {
        for review in [
            json!(null),
            json!(["missing"]),
            json!({"plan":"missing","limit":0}),
            json!({"plan":"missing","full":true}),
            json!({"plan":"missing","bad":true}),
        ] {
            let response = run(&json!({"version":1,"top":"a.xum","review":review}));
            assert_eq!(response["diagnostic"]["code"], "E_REQUEST");
        }
        for extra in [
            json!({"capture":true}),
            json!({"emit":["ir"]}),
            json!({"sim":"input"}),
            json!({"engine":"orc"}),
            json!({"extensions":["dir"]}),
            json!({"params":{"W":3}}),
        ] {
            let mut request = json!({"version":1,"top":"a.toml","review":{"plan":"missing"}});
            request
                .as_object_mut()
                .unwrap()
                .extend(extra.as_object().unwrap().clone());
            assert_eq!(run(&request)["diagnostic"]["code"], "E_REQUEST");
        }
    });
}

#[test]
fn intent_does_not_trust_labels_or_equate_a_local_success_with_a_full_review() {
    let root = Path::new("experiments/stage164").canonicalize().unwrap();
    let source = root.join("hold.xum");
    let query = json!({"version":1,"top":"hold.xum","review":{"plan":"fix.json"}});
    session(&root, |run| {
        let mut req = query.clone();
        req["review"]["baseline"] = run(&query)["snapshot"].take();
        req["overlays"] =
            json!({source.to_str().unwrap():fs::read_to_string(root.join("partial.xum")).unwrap()});
        let partial = run(&req);
        let report = &partial["review"];
        assert_eq!(partial["ok"], false, "{partial}");
        assert_eq!(
            report["tests"]["priority"]["diagnostic"]["event"]["actual"],
            5
        );
        assert_eq!(
            report["intent"]["evidence"]["stall"]["original"]["diagnostic"]["event"]["actual"],
            9
        );
        assert_eq!(
            report["intent"]["decisions"]["priority"]["run"],
            "distinct_trace"
        );
        req["overlays"][source.to_str().unwrap()] =
            json!(fs::read_to_string(root.join("fixed.xum")).unwrap());
        let fixed = run(&req);
        let report = &fixed["review"];
        assert_eq!(fixed["ok"], true, "{fixed}");
        assert_eq!(report["selection"]["scope"], "focused");
        assert_eq!(report["selection"]["deferred"], json!(["short"]));
        assert_eq!(
            report["intent"]["decisions"]["short"]["covered_by"],
            "stall"
        );
        assert_eq!(
            report["intent"]["evidence"]["stall"]["first_trigger"]["index"],
            3
        );
        req["review"]["full"] = json!(true);
        let full = run(&req);
        assert_eq!(full["ok"], true);
        assert_eq!(full["review"]["selection"]["scope"], "full");
        assert_eq!(full["review"]["tests"]["short"]["checked"], 2);
    });
}

#[test]
fn independent_expectations_do_not_replace_a_fix_witness_or_refactor_comparison() {
    let w = Work::copy(
        "intent",
        "experiments/stage164",
        &["hold.xum", "idle.jsonl"],
    );
    let top = w.0.join("hold.xum");
    let draft = fs::read_to_string(&top)
        .unwrap()
        .replace("take ? data : saved", "take ? data : 0");
    let mut rows = fs::read_to_string(w.0.join("idle.jsonl")).unwrap();
    // Only an unasserted row changes. A trusted old implementation must be
    // compared on that row too when the request is an equivalent refactor.
    rows.push_str("{\"inputs\":{\"rst\":0,\"flush\":0,\"take\":0,\"data\":0}}\n");
    fs::write(w.0.join("all.jsonl"), rows).unwrap();
    session(&w.0, |run| {
        let mut compare = |intent: Value| {
            let plan = json!({"intent":intent, "tests":[{"name":"idle","sim":"all.jsonl"}]});
            fs::write(w.0.join("review.json"), plan.to_string()).unwrap();
            let mut req = json!({"version":1,"top":"hold.xum","review":{"plan":"review.json"}});
            let base = run(&req);
            if base["ok"] == false {
                return base;
            }
            req["review"]["baseline"] = base["snapshot"].clone();
            req["overlays"] = json!({top.to_str().unwrap():draft});
            run(&req)
        };
        let r = compare(json!({"kind":"refactor"}));
        assert_eq!(r["ok"], false);
        assert_eq!(
            r["review"]["intent"]["uncovered"][0]["first"],
            json!({"sample":3,"phase":"after"})
        );
        let r = compare(json!({"kind":"fix","witness":"idle"}));
        assert_eq!(
            r["review"]["intent"]["uncovered"][0]["reason"],
            "original_failure_not_reproduced"
        );
        let r = compare(
            json!({"kind":"feature","witness":"idle","triggers":{"idle":{"inputs":{"take":1}}}}),
        );
        assert_eq!(r["ok"], true, "{r}");
        let r = compare(
            json!({"kind":"feature","witness":"idle","triggers":{"idle":{"inputs":{"take":0}}}}),
        );
        assert_eq!(
            r["review"]["intent"]["uncovered"][0]["reason"],
            "uncovered_trigger"
        );
        for intent in [
            Value::Null,
            json!({"kind":"feature"}),
            json!({"kind":"fix","witness":"ghost"}),
        ] {
            assert_eq!(compare(intent)["diagnostic"]["code"], "E_ASSIST");
        }
    });
}

#[test]
#[cfg(feature = "static-generate")]
fn mutation_detectors_require_the_same_configuration_and_mode() {
    let root = Work::copy(
        "campaign",
        "experiments/stage158params",
        &["count.xum", "input.jsonl"],
    );
    let plan = json!({"tests":[{"name":"invert","sim":"input.jsonl"}],
        "mutants":[{"name":"drop", "file":"count.xum", "changes":[[" ^ 255"," ^ 0"]]}]});
    fs::write(root.0.join("campaign.json"), plan.to_string()).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .current_dir(&root.0)
        .args([
            "mutants",
            "count.xum",
            "-P",
            "INVERT=true",
            "-P",
            "N=3",
            "--plan",
            "campaign.json",
        ])
        .output()
        .unwrap();
    assert!(out.status.success(), "{out:?}");
    let campaign: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(
        campaign["reference"]["tests"]["invert"]["params"],
        json!({"N":3,"INVERT":true})
    );
    fs::write(root.0.join("history.json"), out.stdout).unwrap();
    let source = root.0.join("count.xum");
    session(&root.0, |run| {
        for (mode, n) in [("sim", 3), ("events", 3), ("sim", 259)] {
            let policy = json!({"intent":{"kind":"refactor","mutations":"history.json"},
                "tests":[{"name":"invert", (mode):"input.jsonl"}]});
            fs::write(root.0.join("plan.json"), policy.to_string()).unwrap();
            let mut q = json!({"version":1,"top":"count.xum","params":{"INVERT":true,"N":n},
                "review":{"plan":"plan.json"}});
            q["review"]["baseline"] = run(&q)["snapshot"].take();
            q["overlays"] = json!({source.to_str().unwrap():fs::read_to_string(&source).unwrap()});
            let response = run(&q);
            let report = &response["review"];
            assert_eq!(report["tests"]["invert"]["status"], "passed", "{response}");
            if mode == "sim" && n == 3 {
                assert_eq!(response["ok"], true, "{response}");
            } else {
                assert_eq!(response["ok"], false, "{response}");
                assert_eq!(
                    report["intent"]["uncovered"][0]["reason"],
                    "detector_configuration"
                );
            }
        }
    });
}
