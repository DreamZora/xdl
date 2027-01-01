//! Exercise budget and report failures through the installed CLI surface.
//! The companion stage129 check measures real cells with an explicit tool.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Files(PathBuf);

impl Files {
    fn new(name: &str) -> Self {
        let root =
            std::env::temp_dir().join(format!("xumi resources {name} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        Self(root)
    }

    fn put(&self, name: &str, bytes: impl AsRef<[u8]>) -> String {
        let path = self.0.join(name);
        fs::write(&path, bytes).unwrap();
        path.into_os_string().into_string().unwrap()
    }
}

impl Drop for Files {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn command(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .args(args)
        .output()
        .unwrap()
}

fn report(args: &[&str], exit: i32) -> Value {
    let out = command(args);
    assert_eq!(out.status.code(), Some(exit), "{out:?}");
    serde_json::from_slice(&out.stdout).unwrap()
}

#[test]
fn check_path_limits_and_unavailable_metrics_without_a_tool() {
    let files = Files::new("limits");
    let path = files.put(
        "limits.toml",
        r#"
[[rule]]
metric = "estimate.register_bits"
path = "axis_pair.horizontal"
max = 8
[[rule]]
metric = "estimate.register_bits"
max_delta = 0
"#,
    );
    let before = "experiments/stage113/synth/axis/old.xum";
    let after = "experiments/stage113/synth/axis/new.xum";
    let run = |new, code| {
        report(
            &[
                "diff",
                before,
                new,
                "--json",
                "--lib",
                "experiments/stage113/synth/axis/sample_word.xum",
                "--budget",
                &path,
            ],
            code,
        )
    };
    let diff = run(after, 2);
    assert_eq!(diff["format"], "xumi-diff-v1");
    assert_eq!(diff["synthesis"]["status"], "exceeded");
    let rules = &diff["synthesis"]["budget"];
    assert_eq!(rules[0]["actual"], 8);
    assert_eq!(rules[0]["status"], "ok");
    assert_eq!(rules[1]["delta"], 8);
    assert_eq!(run(before, 0)["synthesis"]["status"], "ok");
    files.put(
        "limits.toml",
        "[[rule]]\nmetric='sv.mapped.flops'\nmax=100\n",
    );
    let missing = run(after, 5);
    assert_eq!(missing["synthesis"]["status"], "uncovered");
    assert!(missing["synthesis"]["budget"][0]["actual"].is_null());
}

#[test]
fn changing_the_image_invalidates_the_report_not_the_declared_size() {
    let files = Files::new("image");
    let path = files.put("code.hex", "0a\n10\nff\n");
    let option = format!("CODE={path}");
    let args = ["resources", "examples/storage/rom.xum", "--image", &option];
    let mut before = report(&args, 0);
    let prior = files.put("before.json", before.to_string());
    files.put("code.hex", "0a\n00\nff\n");
    let next = report(&[&args[..], &["--compare", &prior]].concat(), 0);
    let delta = &next["comparison"];
    assert_eq!(delta["direct_paths"], json!(["Rom"]));
    assert_eq!(delta["inputs"]["images"], json!(["CODE"]));
    assert_eq!(delta["estimate"]["state_bits"], 0);
    assert_eq!(delta["outputs"].as_array().unwrap().len(), 4);
    assert!(delta["edits"]["Rom.table"].is_object());
    before["estimate"]["state_bits"] = json!(12);
    files.put("before.json", before.to_string());
    let out = command(&[&args[..], &["--compare", &prior]].concat());
    assert_eq!(out.status.code(), Some(1));
    assert!(out.stdout.is_empty());
    assert!(String::from_utf8_lossy(&out.stderr).contains("digest mismatch"));
}

#[test]
fn verify_all_gate_rows_before_synthesis_options_even_without_yosys() {
    let files = Files::new("netmap");
    let source = "examples/adder/next.xum";
    let mut map = report(&[source, "--emit", "netmap"], 0);
    let path = files.put("map.json", map.to_string());
    let args = ["resources", source, "--verify-map", &path];
    let baseline = report(&["resources", source], 0);
    assert_eq!(report(&args, 0), baseline);
    for target in ["sv", "v", "rtlil", "gates"] {
        assert_eq!(
            baseline["outputs"][target],
            map["outputs"][target]["sha256"]
        );
    }

    let mut wrong_output = map.clone();
    wrong_output["outputs"]["sv"]["sha256"] = json!("stale");
    files.put("map.json", wrong_output.to_string());
    let error = command(&args);
    assert_eq!(error.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&error.stderr).contains("mismatch in outputs"));

    // Neither the four RTL digests nor the logical counts detect a changed
    // gate coordinate. An invalid synthesis request must not mask it either.
    let row = &mut map["definitions"]["Adder"]["netlists"]["gates"]["cells"]["$xumi$c0"];
    assert!(row["line"].is_number());
    row["line"] = json!(0);
    files.put("map.json", map.to_string());
    let bad = command(&[&args[..], &["--synth", "all"]].concat());
    assert_eq!(bad.status.code(), Some(1));
    assert!(bad.stdout.is_empty());
    assert!(String::from_utf8_lossy(&bad.stderr).contains("E_STALE_MAP"));
}

#[test]
fn project_inventory_runs_declared_tests_and_keeps_constraints() {
    let report = report(
        &["resources", "experiments/hierarchy_probe/rig/xumi.toml"],
        0,
    );
    assert_eq!(report["inputs"]["traces"]["first_frames"]["checked"], 96);
    assert_eq!(report["inputs"]["timing"].as_array().unwrap().len(), 2);
    assert_eq!(report["paths"].as_object().unwrap().len(), 25);
    assert_eq!(report["estimate"]["register_bits"], 190);
}
