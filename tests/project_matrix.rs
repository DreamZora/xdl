//! Named configurations share hardware definitions, never stimuli or state.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

const MANIFEST: &str = r#"version = 1
top = "root"
source = "root.xum"
params = { B = 4 }
tests = { step = "first.jsonl" }

[[config]]
name = "default"

[[config]]
name = "wide"
params = { B = 7 }
tests = { step = "wide.jsonl" }

[[config]]
name = "alternate"
source = "right.xum"
tests = { step = "first.jsonl" }
"#;

struct Fixture(PathBuf);
impl Fixture {
    fn new(name: &str) -> Self {
        let tmp =
            Self(std::env::temp_dir().join(format!("xumi matrix {name} {}", std::process::id())));
        fs::create_dir(&tmp.0).unwrap();
        tmp.write("xumi.toml", MANIFEST);
        tmp.write(
            "root.xum",
            "module root[B:pos=1](in a:uint[B], out q:uint[B]) {drive q=a}",
        );
        tmp.write(
            "right.xum",
            "module root[B:pos=1](in a:uint[B], out q:uint[B]) {drive q=a ^ 0}",
        );
        tmp.write("first.jsonl", r#"{"inputs":{"a":7},"expect":{"q":7}}"#);
        tmp.write("wide.jsonl", r#"{"inputs":{"a":83},"expect":{"q":83}}"#);
        tmp
    }

    fn write(&self, name: &str, data: &str) {
        fs::write(self.0.join(name), data).unwrap();
    }
    fn run(&self, args: &[&str], code: Option<&str>) -> Value {
        let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args(["project", "xumi.toml"])
            .args(args)
            .output()
            .unwrap();
        if let Some(code) = code {
            assert_eq!(result.status.code(), Some(1), "{result:?}");
            assert!(result.stdout.is_empty());
            let error: Value = serde_json::from_slice(&result.stderr).unwrap();
            assert_eq!(error["code"], code, "{error}");
            error
        } else {
            assert!(result.status.success(), "{result:?}");
            assert!(result.stderr.is_empty());
            if args.contains(&"--emit") {
                Value::String(String::from_utf8(result.stdout).unwrap())
            } else {
                serde_json::from_slice(&result.stdout).unwrap()
            }
        }
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn changes_are_scoped_to_the_effective_selection_and_failures_preserve_history() {
    let w = Fixture::new("inputs");
    let args = ["--matrix", "--cache", "cache"];
    let first = w.run(&args, None);
    assert_eq!(first["order"], json!(["default", "wide", "alternate"]));
    let chosen = &first["configs"]["alternate"];
    assert_eq!(chosen["params"]["B"], 4);
    assert_eq!(chosen["comparison"]["changed"], true);
    assert_eq!(chosen["comparison"]["new"]["metrics"]["logic_ops"], 1);
    assert_eq!(
        chosen["from_previous"]["units"]["@root"]["config"],
        json!(["params", "source", "tests"])
    );

    let cache = w.0.join("cache");
    let history = cache.join("matrix.json");
    let old = fs::read(&history).unwrap();
    w.write("xumi.toml", &MANIFEST.replace("B = 7", "B = 9"));
    w.write(
        "right.xum",
        "module root[B:pos=1](in a:uint[B], out q:uint[B]) {drive q=a ^ 1}",
    );
    let failure = w.run(&args, Some("E_MISMATCH"));
    assert_eq!(failure["completed"], json!(["default", "wide"]));
    assert_eq!(failure["config"], "alternate");
    assert_eq!(failure["diagnostic"]["event"]["actual"], 6);
    assert_eq!(fs::read(&history).unwrap(), old);
    assert_eq!(fs::read_dir(&cache).unwrap().count(), 4);

    w.write(
        "right.xum",
        "module root[B:pos=1](in a:uint[B], out q:uint[B]) {drive q=a ^ 0}",
    );
    let repaired = w.run(&args, None);
    assert_eq!(
        repaired["configs"]["wide"]["since_last_pass"],
        json!({"units":{"@root":{"config":["params"]}}})
    );
    for (name, state) in [
        ("default", "reused"),
        ("wide", "rebuilt"),
        ("alternate", "reused"),
    ] {
        let unit = &repaired["configs"][name]["units"]["@root"];
        assert_eq!(unit["state"], state);
        let cold = w.run(&["--config", name], None);
        assert_eq!(unit["sha256"], cold["units"]["@root"]["sha256"]);
        assert_eq!(unit["traces"], cold["units"]["@root"]["traces"]);
    }
    w.write("xumi.toml", MANIFEST);
    let restored = w.run(&args, None);
    assert_eq!(
        restored["configs"]["wide"]["units"]["@root"]["state"],
        "reused"
    );
    assert_eq!(
        restored["configs"]["wide"]["comparison"],
        first["configs"]["wide"]["comparison"]
    );
    let inputs = w.run(&["--config", "wide", "--inputs"], None);
    assert_eq!(inputs["design"]["params"]["B"], 7);
    for target in ["gates", "rtlil"] {
        let netlist = w.run(&["--config", "wide", "--emit", target], None);
        assert!(netlist.as_str().unwrap().contains("wire width 7 input"));
    }
}

#[test]
fn locked_packages_and_root_overrides_share_only_checked_results() {
    let w = Fixture::new("lock");
    w.write("lib.xum", "module leaf(in a:bit,out q:bit){drive q=a}");
    w.write(
        "lib.toml",
        "version=1\ntop='leaf'\nsource='lib.xum'\n[package]\nname='lib'\nversion='1.0.0'\n",
    );
    let source = MANIFEST.replace(
        "[[config]]\nname = \"default\"",
        "[dependencies]\nlib={path='lib.toml',version='1.0.0'}\n[[config]]\nname = \"default\"",
    );
    w.write("xumi.toml", &source);
    w.run(&["--write-lock"], None);
    let args = ["--matrix", "--locked"];
    let good = w.run(&args, None);
    assert_eq!(
        good["configs"]["default"]["units"]["lib"]["state"],
        "rebuilt"
    );
    assert_eq!(good["configs"]["wide"]["units"]["lib"]["state"], "reused");
    w.write("lib.xum", "module leaf(in a:bit,out q:bit){drive q=!a}");
    let failure = w.run(&args, Some("E_LOCK"));
    assert_eq!(failure["config"], "default");
    assert_eq!(
        failure["changed"],
        json!(["packages", "lib", "sha256", "lib.xum"])
    );
}

#[test]
fn invalid_and_untested_selections_do_not_pass_silently() {
    let w = Fixture::new("reject");
    w.run(&["--matrix", "--emit", "sv"], Some("E_REQUEST"));
    w.run(&["--matrix", "--write-lock"], Some("E_LOCK"));
    w.run(&["--config", "typo"], Some("E_CONFIG"));
    w.write(
        "xumi.toml",
        &MANIFEST.replace("name = \"wide\"", "name = \"default\""),
    );
    w.run(&["--matrix"], Some("E_CONFIG"));
    w.write("xumi.toml", &MANIFEST.replace("step = \"wide.jsonl\"", ""));
    let err = w.run(&["--matrix"], Some("E_CONFIG"));
    assert_eq!(err["config"], "wide");
    w.write("xumi.toml", MANIFEST.split("[[config]]").next().unwrap());
    w.run(&["--matrix"], Some("E_CONFIG"));
    assert_eq!(w.run(&[], None)["status"], "passed");
}
