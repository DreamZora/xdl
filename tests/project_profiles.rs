//! A physical preference follows the selected root, not its neighbors or dependencies.
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

const MANIFEST: &str = include_str!("../experiments/stage185/project/xumi.toml");

struct Work(PathBuf);

impl Work {
    fn new(label: &str) -> Self {
        let dir =
            std::env::temp_dir().join(format!("xumi profiles {label} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        for file in ["xumi.toml", "demo.xum", "truth.jsonl"] {
            fs::copy(
                format!("experiments/stage185/project/{file}"),
                dir.join(file),
            )
            .unwrap();
        }
        Self(dir)
    }

    fn write(&self, name: &str, data: impl AsRef<[u8]>) {
        fs::write(self.0.join(name), data).unwrap();
    }

    fn command(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.env_clear().current_dir(&self.0);
        cmd
    }

    fn run(&self, args: &str, error: Option<&str>) -> Value {
        let out = self
            .command()
            .args(["project", "xumi.toml"])
            .args(args.split_whitespace())
            .output()
            .unwrap();
        if let Some(code) = error {
            assert_eq!(out.status.code(), Some(1), "{out:?}");
            assert!(out.stdout.is_empty());
            let diagnostic: Value = serde_json::from_slice(&out.stderr).unwrap();
            assert_eq!(diagnostic["code"], code, "{diagnostic}");
            diagnostic
        } else {
            assert!(out.status.success() && out.stderr.is_empty(), "{out:?}");
            if args.contains("--emit") {
                Value::String(String::from_utf8(out.stdout).unwrap())
            } else {
                serde_json::from_slice(&out.stdout).unwrap()
            }
        }
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn one_lock_covers_nine_profiles_without_changing_the_front_end() {
    let work = Work::new("matrix");
    let root = work.run("--write-lock", None);
    let revision = &root["implementation"]["revision"];
    assert!(revision.as_str().is_some_and(|v| !v.is_empty()));
    let inherited = json!({"source":"project","opt":"area-2","revision":revision});
    assert_eq!(root["implementation"], inherited);
    let lock = &root["lock"]["implementation"];
    assert_eq!(lock["opt"], "area-2");
    assert_eq!(lock["revision"], *revision);
    assert_eq!(lock["config"].as_object().unwrap().len(), 8);
    assert!(lock["config"].get("inherit").is_none());
    let matrix = work.run("--matrix --locked", None);
    let rows = &matrix["configs"];
    assert_eq!(rows["inherit"]["implementation"], inherited);
    for (name, opt) in [
        ("fast", "timing-3"),
        ("share", "area-1"),
        ("compact", "area-3"),
        ("sum", "balanced-1"),
        ("square", "balanced-2"),
        ("worst", "balanced-3"),
        ("near", "timing-1"),
        ("replicate", "timing-2"),
    ] {
        assert_eq!(lock["config"][name], opt);
        assert_eq!(
            rows[name]["implementation"],
            json!({"source":"config","opt":opt,"revision":revision})
        );
    }
    assert_eq!(rows.as_object().unwrap().len(), 9);
    for row in rows.as_object().unwrap().values() {
        let unit = &row["units"]["@root"];
        assert_eq!(unit["traces"]["truth"]["checked"], 4);
        assert_eq!(unit["sha256"], root["units"]["@root"]["sha256"]);
        assert_eq!(row["comparison"]["changed"], false);
    }
    for target in ["rtlil", "gates"] {
        assert_eq!(
            work.run(&format!("--config fast --emit {target}"), None),
            work.run(&format!("--emit {target}"), None)
        );
    }
    let mut child = work
        .command()
        .arg("--session-v1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    for name in ["fast", "inherit"] {
        let request = json!({"version":1, "top":"xumi.toml", "project":{"config":name, "plan":true,"locked":true}});
        writeln!(input, "{request}").unwrap();
    }
    drop(input);
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success(), "{out:?}");
    let replies: Vec<Value> = serde_json::Deserializer::from_slice(&out.stdout)
        .into_iter()
        .collect::<Result<_, _>>()
        .unwrap();
    assert_eq!(replies.len(), 2);
    for (reply, name) in replies.iter().zip(["fast", "inherit"]) {
        let plan = work.run(&format!("--config {name} --locked --plan"), None);
        assert_eq!(reply["project"], plan);
        for mode in ["--inputs", "--summary"] {
            let result = work.run(&format!("--config {name} --locked {mode}"), None);
            assert_eq!(result["implementation"], rows[name]["implementation"]);
            if mode == "--summary" {
                assert_eq!(result["identity"], plan["identity"]);
                assert_eq!(result["checked"], 4);
            }
        }
        assert_eq!(plan["implementation"], rows[name]["implementation"]);
    }
}

#[test]
fn io_timing_does_not_require_clock_levels_in_implicit_project_tests() {
    let work = Work::new("reference clock");
    let top = include_str!("../experiments/stage185/hardware/lanes/lanes.xum").replace(
        "drive q = a ^ b",
        "inst logic_pair = demo(a = a, b = b) drive q = logic_pair.q",
    );
    work.write("lanes.xum", top);
    work.write(
        "xumi.toml",
        MANIFEST
            .replace("top = \"demo\"", "top = \"lanes\"")
            .replace(
                "source = \"demo.xum\"",
                "source = \"lanes.xum\"\nlibs = [\"demo.xum\"]",
            ),
    );
    let root = work.run("--write-lock", None);
    let trace = &root["units"]["@root"]["traces"]["truth"];
    assert_eq!(trace["checked"], 4);
    let lock = work.0.join("xumi.lock");
    let saved = fs::read(&lock).unwrap();
    let truth = include_str!("../experiments/stage185/project/truth.jsonl");
    for (edit, message) in [
        (
            truth.replacen("\"b\":1", "\"b\":1,\"clk\":1", 1),
            "unexpected input clk",
        ),
        (truth.replacen(",\"b\":1", "", 1), "missing input b"),
    ] {
        work.write("truth.jsonl", edit);
        let err = work.run("--write-lock", Some("E_VECTOR"));
        assert_eq!(err["diagnostic"]["event"]["index"], 2);
        assert!(err["message"].as_str().unwrap().contains(message), "{err}");
        assert_eq!(fs::read(&lock).unwrap(), saved);
    }
    work.write("truth.jsonl", truth);
    let err = work.run("--events --locked", Some("E_VECTOR"));
    assert!(
        err["message"]
            .as_str()
            .unwrap()
            .contains("missing input clk"),
        "{err}"
    );
    work.write("truth.jsonl", truth.replace("\"a\":", "\"clk\":0,\"a\":"));
    let events = work.run("--events --locked", None);
    assert_eq!(events["units"]["@root"]["traces"]["truth"]["events"], 4);
    work.write("truth.jsonl", truth);
    let matrix = work.run("--matrix --locked", None);
    let rows = matrix["configs"].as_object().unwrap();
    assert_eq!(rows.len(), 9);
    for row in rows.values() {
        assert_eq!(&row["units"]["@root"]["traces"]["truth"], trace);
    }
}

#[test]
fn reject_stale_overrides_and_revision_then_restore_the_original_identity() {
    let work = Work::new("change");
    let matrix = "--matrix --locked --cache cache";
    let fast = "--config fast --locked --plan";
    let root = "--locked --plan";
    work.run("--write-lock", None);
    work.run(matrix, None);
    let before = work.run(fast, None);
    let original = work.run(root, None);
    let lock = fs::read_to_string(work.0.join("xumi.lock")).unwrap();
    let mut stale = original["lock"].clone();
    stale["implementation"]["revision"] = json!("stale");
    work.write(
        "xumi.lock",
        format!("{}\n", serde_json::to_string_pretty(&stale).unwrap()),
    );
    assert_eq!(
        work.run(fast, Some("E_LOCK"))["changed"],
        json!(["implementation", "revision"])
    );
    work.write("xumi.lock", &lock);
    work.write("xumi.toml", MANIFEST.replace("area-2", "area-3"));
    assert_eq!(
        work.run(root, Some("E_LOCK"))["changed"],
        json!(["implementation", "opt"])
    );
    work.write("xumi.toml", MANIFEST.replace("timing-3", "timing-2"));
    assert_eq!(
        work.run(matrix, Some("E_LOCK"))["changed"],
        json!(["implementation", "config", "fast"])
    );
    assert_eq!(fs::read_to_string(work.0.join("xumi.lock")).unwrap(), lock);
    work.run("--write-lock", None);
    let edited = work.run(fast, None);
    assert_ne!(edited["identity"], before["identity"]);
    assert_eq!(edited["implementation"]["opt"], "timing-2");
    assert_eq!(work.run(root, None)["identity"], original["identity"]);
    let next = work.run(matrix, None);
    assert_eq!(
        next["configs"]["fast"]["since_last_pass"],
        json!({"implementation":true})
    );
    assert_eq!(next["configs"]["fast"]["units"]["@root"]["state"], "reused");
    assert_eq!(next["configs"]["inherit"]["since_last_pass"], json!({}));
    work.write("xumi.toml", MANIFEST);
    work.run("--write-lock", None);
    assert_eq!(work.run(fast, None), before);
}

#[test]
fn a_config_only_preference_leaves_the_unselected_root_unchanged() {
    let work = Work::new("legacy");
    let base = MANIFEST.split("[implementation]").next().unwrap();
    work.write("xumi.toml", base);
    let old = work.run("--plan", None);
    assert!(old.get("implementation").is_none());
    assert!(old["lock"].get("implementation").is_none());
    work.write(
        "xumi.toml",
        format!("{base}[[config]]\nname='only'\n[config.implementation]\nopt='area-3'\n"),
    );
    work.run("--write-lock", None);
    let plan = work.run("--plan --locked", None);
    assert!(plan.get("implementation").is_none());
    assert_eq!(plan["identity"], old["identity"]);
    assert_eq!(
        work.run("--config only --plan --locked", None)["implementation"]["opt"],
        "area-3"
    );
}

#[test]
fn malformed_profiles_and_transitive_selections_never_write_a_lock() {
    let work = Work::new("invalid");
    for bad in [
        "opt = 'speed-2'",
        "opt = 'area-4'",
        "opt = 2",
        "",
        "opt = 'area-1'\nopt = 'area-3'",
        "opt = 'area-1'\nbudget = 2",
    ] {
        work.write("xumi.toml", MANIFEST.replace("opt = \"area-2\"", bad));
        work.run("--write-lock", Some("E_MANIFEST"));
    }
    work.write("xumi.toml", MANIFEST.replace("timing-3", "timing-0"));
    work.run("--plan", Some("E_MANIFEST"));
    work.write(
        "xumi.toml",
        format!("{MANIFEST}\n[dependencies]\nmid={{path='mid.toml',version='1.0.0'}}"),
    );
    work.write("mid.toml", "version=1\ntop='middle'\nsource='mid.xum'\n[package]\nname='mid'\nversion='1.0.0'\n[dependencies]\nleaf={path='leaf.toml',version='1.0.0'}");
    work.write("mid.xum", "module middle(in d:bit,out q:bit){drive q=d}");
    work.write("leaf.xum", "module leaf(in d:bit,out q:bit){drive q=d}");
    let leaf =
        "version=1\ntop='leaf'\nsource='leaf.xum'\n[package]\nname='leaf'\nversion='1.0.0'\n";
    for setting in [
        "[implementation]",
        "[[config]]\nname='nested'\n[config.implementation]",
    ] {
        work.write("leaf.toml", format!("{leaf}{setting}\nopt='timing-1'"));
        let error = work.run("--write-lock", Some("E_MANIFEST"));
        assert!(error["message"].as_str().unwrap().contains("leaf.toml"));
    }
    assert!(!work.0.join("xumi.lock").exists());
    work.write("leaf.toml", leaf);
    assert_eq!(
        work.run("--write-lock", None)["implementation"]["opt"],
        "area-2"
    );
}
