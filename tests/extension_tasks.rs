//! Legacy locks remain readable; only an explicit root and task authorize execution.
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

const LEGACY: &str = r#"schema=1
name="old"
version="1.2.3"
[files]
adapter="adapter.py"
[tools]
build="adapter"
"#;
const RECIPE: &str = include_str!("../experiments/stage133packages/recipe/package.toml");
const TRACE: &str = include_str!("../experiments/stage133packages/expected.jsonl");
const RUN: &[&str] = &[
    "--run",
    "checkmask",
    "--trust",
    "--input",
    "source=my mask.xum",
    "--input",
    "trace=expected",
    "--param",
    "width=2",
    "-P",
    "M=1",
    "--out",
    "artifacts",
];

struct Case(PathBuf);

impl Case {
    fn new(tag: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi task {} {tag}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        for name in ["old", "recipe"] {
            fs::create_dir(dir.join(name)).unwrap();
        }
        let case = Self(dir);
        case.write("old/package.toml", LEGACY);
        case.write(
            "recipe/test.v",
            include_str!("../experiments/stage133packages/recipe/test.v"),
        );
        case.write(
            "recipe/truth.txt",
            include_str!("../experiments/stage133packages/recipe/truth.txt"),
        );
        case.write("old/adapter.py", "raise AssertionError('must not execute')");
        case.write(
            "recipe/package.toml",
            &format!("{RECIPE}\n[dependencies]\nold='../old'\n"),
        );
        case.write(
            "recipe/test.jsonl",
            include_str!("../experiments/stage133packages/recipe/test.jsonl"),
        );
        case.write(
            "my mask.xum",
            include_str!("../experiments/stage133packages/mask.xum"),
        );
        case.write("expected", TRACE);
        case
    }
    fn write(&self, name: &str, text: &str) {
        fs::write(self.0.join(name), text).unwrap();
    }
    fn call(&self, root: &str, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .env_clear()
            .args(["extensions", "--extension", root])
            .args(args)
            .output()
            .unwrap()
    }
    fn reject(&self, args: &[&str], error: &str) {
        let out = self.call("recipe", args);
        assert!(
            !out.status.success()
                && out.stdout.is_empty()
                && String::from_utf8_lossy(&out.stderr).contains(error),
            "{out:?}"
        );
    }
    fn ok(&self, root: &str, args: &[&str]) -> Value {
        let out = self.call(root, args);
        assert!(out.status.success(), "{out:?}");
        serde_json::from_slice(&out.stdout).unwrap()
    }
}

impl Drop for Case {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn legacy_and_mixed_locks_never_promote_a_private_script() {
    let p = Case::new("lock");
    let lock = p.ok("old", &["--write-lock", "old.lock"]);
    assert_eq!(lock["format"], "xumi-extensions-v1");
    assert!(lock["packages"]["old"].get("schema").is_none());
    let run = p.call(
        "old",
        &[
            "--locked",
            "old.lock",
            "--run",
            "old:build",
            "--trust",
            "--out",
            "artifacts",
        ],
    );
    assert!(
        !run.status.success() && String::from_utf8_lossy(&run.stderr).contains("E_LEGACY"),
        "{run:?}"
    );
    p.reject(
        &["--run", "old:build", "--trust", "--out", "artifacts"],
        "private task",
    );
    p.reject(&["--locked", "old.lock"], "E_LOCK");
    let mixed = p.ok("recipe", &["--write-lock", "mixed.lock"]);
    assert_eq!(mixed["format"], "xumi-extensions-v2");
    assert_eq!(mixed["packages"]["old"]["schema"], 1);
    assert_eq!(mixed["packages"]["lab.mask"]["tasks"][0], "check");
    let compiled = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .current_dir(&p.0)
        .env_clear()
        .args([
            "--extension",
            "recipe",
            "--extension-lock",
            "mixed.lock",
            "--emit",
            "extension-lock",
        ])
        .output()
        .unwrap();
    assert!(compiled.status.success(), "{compiled:?}");
    assert_eq!(
        serde_json::from_slice::<Value>(&compiled.stdout).unwrap(),
        mixed
    );
    p.write("old/adapter.py", "pass");
    p.reject(&["--locked", "mixed.lock"], "E_LOCK");
    assert!(!p.call("old", &["--locked", "old.lock"]).status.success());
    assert!(!p.0.join("artifacts").exists());
}

#[test]
fn task_preflight_rejects_bad_recipes_and_incomplete_authorization() {
    let p = Case::new("auth");
    p.reject(&["--run", "lab.mask:check"], "E_TRUST");
    p.reject(&["--run", "notfound", "--trust"], "unknown or private");
    p.reject(
        &["--run", "checkmask", "--trust", "--out", "artifacts"],
        "missing --input",
    );
    for (before, after) in [
        ("schema = 2", "schema = 1"),
        ("[files]", "[tools]\n[files]"),
        ("${file.vectors}", "${file.missing}"),
        ("stdout = \"result.jsonl\"", "stdout = \"../leak\""),
        ("tool = \"xumi\"", "tool = \"bad/path\""),
        ("parameters = true", "env={ PATH=\".\" }"),
        ("${input.trace}", "bad"),
        ("args = [\"${input.source}\"", "args = [\"process\""),
    ] {
        p.write("recipe/package.toml", &RECIPE.replace(before, after));
        p.reject(&[], "E_EXTENSION");
    }
    p.write(
        "recipe/package.toml",
        &RECIPE
            .replace("tool = \"xumi\"", "tool = \"external\"")
            .replace("parameters = true", "")
            .replace("libraries = true", ""),
    );
    p.reject(
        &["--run", "checkmask", "--trust", "--out", "artifacts"],
        "missing --tool",
    );
    p.write("shim", "#!/bin/sh\nexit 0\n");
    p.reject(
        &[
            "--run",
            "checkmask",
            "--trust",
            "--out",
            "artifacts",
            "--tool",
            "external=shim",
        ],
        "E_TOOL",
    );
    assert!(!p.0.join("artifacts").exists());
}

#[cfg(target_os = "linux")]
#[test]
fn independent_trace_catches_first_difference_and_retry_delivers_checked_files() {
    let p = Case::new("trace");
    p.write("expected", &TRACE.replace("checked\":1", "checked\":0"));
    p.reject(RUN, "line 2");
    assert!(!p.0.join("artifacts").exists());
    p.write("expected", "");
    p.reject(RUN, "empty expectation");
    p.write("expected", TRACE);
    let report = p.ok("recipe", RUN);
    assert_eq!(report["task"], "lab.mask:check");
    assert_eq!(report["steps"][0]["args"][2], "W=2");
    let dir = p.0.join("artifacts");
    assert_eq!(fs::read_to_string(dir.join("result.jsonl")).unwrap(), TRACE);
    assert!(fs::read_to_string(dir.join("design.v"))
        .unwrap()
        .contains("x ^ 2'd1"));
    assert_eq!(
        report,
        serde_json::from_slice::<Value>(&fs::read(dir.join("task.json")).unwrap()).unwrap()
    );
    p.reject(RUN, "E_OUTPUT");
    assert_eq!(fs::read_to_string(dir.join("result.jsonl")).unwrap(), TRACE);
}

#[cfg(target_os = "linux")]
#[test]
fn a_step_cannot_change_the_copy_of_user_data_seen_by_the_next_step() {
    let p = Case::new("data");
    p.write(
        "recipe/package.toml",
        r#"schema=2
name="lab.mask"
version="2.0.0"
[tasks.check]
data=true
[[tasks.check.steps]]
tool="xumi"
args=["${input.source}", "--emit", "v", "-o", "memory.hex"]
[[tasks.check.steps]]
tool="xumi"
args=["${input.source}", "--sim", "memory.hex"]
"#,
    );
    p.write("memory.hex", "01\n");
    p.reject(
        &[
            "--run",
            "lab.mask:check",
            "--trust",
            "--out",
            "artifacts",
            "--input",
            "source=my mask.xum",
            "--data",
            "memory.hex",
        ],
        "E_CHANGED: staged data",
    );
    assert_eq!(fs::read_to_string(p.0.join("memory.hex")).unwrap(), "01\n");
    assert!(!p.0.join("artifacts").exists());
}

#[cfg(target_os = "linux")]
#[test]
fn task_rebuild_reads_only_declared_inputs_and_does_not_replace_delivered_files() {
    let p = Case::new("rebuild");
    let recipe = r#"schema=2
name="lab.mask"
version="2.1.0"
[files]
source="mask.xum"
[tasks.emit]
optional_inputs={design="source"}
identifiers={format="v"}
[[tasks.emit.steps]]
tool="xumi"
args=["${input.design}","--emit","${param.format}"]
stdout="result"
"#;
    p.write(
        "recipe/mask.xum",
        include_str!("../experiments/stage133packages/mask.xum"),
    );
    p.write("recipe/package.toml", recipe);
    let emit = ["--run", "lab.mask:emit", "--trust", "--out", "delivery"];
    let check = [&emit[..], &["--check"]].concat();
    p.reject(&check, "expected an existing directory");
    for invalid in [
        "format=--help",
        "format=1name",
        "format=a:bad",
        "format=a.b",
        "format=a b",
    ] {
        p.reject(&[&emit[..], &["--param", invalid]].concat(), "E_PARAM");
    }
    let task = p.ok("recipe", &emit);
    assert_eq!(task["params"]["format"], "v");
    assert!(task["inputs"]["design"]["path"]
        .as_str()
        .unwrap()
        .ends_with("recipe/mask.xum"));
    let receipt = p.0.join("delivery/task.json");
    let original = fs::read(&receipt).unwrap();
    let duplicate = task.to_string().replacen("{", r#"{"task":"wrong", "#, 1);
    p.write("delivery/task.json", &duplicate);
    p.reject(&check, "E_STALE_TASK");
    fs::write(&receipt, &original).unwrap();
    let result = p.0.join("delivery/result");
    let contents = fs::read(&result).unwrap();
    p.reject(
        &[&check[..], &["--param", "format=sv"]].concat(),
        "E_STALE_TASK",
    );
    p.reject(
        &[&check[..], &["--input", "design=my mask.xum"]].concat(),
        "E_STALE_TASK",
    );
    p.write("delivery/result", "modified");
    p.reject(&check, "changed output");
    // A replaced receipt that agrees with the edited file must still fail
    // after a fresh build, without overwriting the evidence.
    use sha2::{Digest, Sha256};
    let mut replaced = task.clone();
    let sha = Sha256::digest("modified")
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect::<String>();
    replaced["steps"][0]["outputs"]["result"] = Value::String(sha);
    p.write("delivery/task.json", &replaced.to_string());
    p.reject(&check, "rebuilt output differs");
    assert_eq!(fs::read_to_string(&result).unwrap(), "modified");
    fs::write(result, contents).unwrap();
    fs::write(&receipt, &original).unwrap();
    assert_eq!(p.ok("recipe", &check)["verified"], true);
    assert_eq!(fs::read(receipt).unwrap(), original);
    for (from, to) in [
        (
            "identifiers={format=\"v\"}",
            "identifiers={format=\"2bad\"}",
        ),
        (
            "optional_inputs={design=\"source\"}",
            "optional_inputs={design=\"missing\"}",
        ),
        (
            "identifiers={format=\"v\"}",
            "identifiers={format=\"v\"}\ndefaults={format=1}",
        ),
        ("${input.design}", "${param.format}"),
        ("${param.format}", "prefix ${param.format}"),
        ("[tasks.emit]", "[tasks.emit]\ntransient=[\"absent\"]"),
    ] {
        p.write("recipe/package.toml", &recipe.replace(from, to));
        p.reject(&[], "E_EXTENSION");
    }
}
