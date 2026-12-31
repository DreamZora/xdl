//! An external client negotiates the interfaces it actually consumes.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Fixture(PathBuf);

impl Fixture {
    fn new(name: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xumi compat {name} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        Self(root)
    }

    fn write(&self, file: &str, text: &str) {
        let path = self.0.join(file);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }

    fn invoke(&self, args: &[&str], code: Option<&str>) -> Value {
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .env_clear()
            .args(args)
            .output()
            .unwrap();
        if let Some(code) = code {
            assert_eq!(output.status.code(), Some(1), "{output:?}");
            assert!(output.stdout.is_empty(), "{output:?}");
            let error: Value = serde_json::from_slice(&output.stderr).unwrap();
            assert_eq!(error["code"], code, "{error}");
            error
        } else {
            assert!(output.status.success(), "{output:?}");
            serde_json::from_slice(&output.stdout).unwrap()
        }
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn capabilities_match_the_target_and_fail_closed_on_unknown_versions() {
    let f = Fixture::new("describe");
    let available = f.invoke(&["compat", "describe"], None);
    assert_eq!(available["supported"]["session"], json!([1]));
    assert_eq!(available["supported"]["diagnostic"], json!([1]));
    assert_eq!(
        available["engines"]
            .as_array()
            .unwrap()
            .contains(&json!("orc")),
        cfg!(feature = "llvm-orc")
    );
    let check = ["compat", "check", "api.toml"];
    f.write("api.toml", "session=[8,1]\ndiagnostic=[1]\nextension=[2,1]");
    assert_eq!(
        f.invoke(&check, None)["selected"],
        json!({"session":1,"diagnostic":1,"extension":2})
    );
    f.write("api.toml", "session=[2]");
    let error = f.invoke(&check, Some("E_COMPAT"));
    assert_eq!(error["interface"], "session");
    assert_eq!(error["supported"], json!([1]));
    assert_eq!(error["requested"], json!([2]));
    for bad in [
        "",
        "session=[]",
        "session=[0]",
        "session=1",
        "sessions=[1]",
        "session=[1]\nsession=[2]",
    ] {
        f.write("api.toml", bad);
        f.invoke(&check, Some("E_REQUEST"));
    }
}

#[test]
fn mixed_extension_closures_require_every_schema_and_explicit_task_roots() {
    let f = Fixture::new("mixed");
    f.write(
        "old/package.toml",
        r#"schema=1
name="old"
version="1.0.0"
[files]
t="legacy.py"
[tools]
legacy="t"
"#,
    );
    f.write("old/legacy.py", "raise AssertionError('never execute')");
    f.write(
        "new/package.toml",
        r#"schema=2
name="new"
version="2.0.0"
[dependencies]
old="../old"
[[tasks.describe.steps]]
tool="xumi"
args=["${input.source}", "--emit", "signature"]
stdout="text"
"#,
    );
    let check = [
        "compat",
        "check",
        "api.toml",
        "--extension",
        "new",
        "--task",
        "new:describe",
    ];
    f.write("api.toml", "extension=[2]\ntask=[2]");
    let e = f.invoke(&check, Some("E_COMPAT"));
    assert_eq!(e["observed"], json!([1, 2]));
    f.write(
        "api.toml",
        "extension=[1,2]\ntask=[2]\nextension_lock=[1,2]",
    );
    let reply = f.invoke(&check, None);
    assert_eq!(reply["selected"]["extension_lock"], 2);
    assert_eq!(reply["resolved_tasks"], json!(["new:describe"]));
    f.invoke(
        &[
            "compat",
            "check",
            "api.toml",
            "--extension",
            "new",
            "--task",
            "old:legacy",
        ],
        Some("E_TASK"),
    );
    f.invoke(
        &[
            "compat",
            "check",
            "api.toml",
            "--extension",
            "old",
            "--task",
            "old:legacy",
        ],
        Some("E_LEGACY"),
    );
    assert!(!f.0.join("text").exists());
}

const MIGRATE: &[&str] = &[
    "compat",
    "migrate",
    "v1",
    "v2",
    "app/xumi.toml",
    "--out",
    "installed",
];
const SOURCE: &str = "module sample(in x:uint[8],in en:bit,out y:uint[8]){drive y=en ? x : 0}";
const VECTOR: &str = r#"{"inputs":{"x":9,"en":1},"expect":{"y":9}}"#;

fn build_pair(name: &str) -> Fixture {
    let f = Fixture::new(name);
    for root in ["v1", "v2"] {
        let file = format!("{root}/app/xumi.toml");
        f.write(
            &file,
            r#"version=1
top="sample"
source="top.xum"
library_roots=["../deps"]
[tests]
suite="pins.jsonl"
"#,
        );
        f.write(&format!("{root}/app/pins.jsonl"), VECTOR);
        f.write(
            &format!("{root}/app/top.xum"),
            &format!("// {root}\n{SOURCE}"),
        );
        f.write(
            &format!("{root}/deps/private"),
            "never include unused inputs",
        );
        f.invoke(&["project", &file, "--write-lock"], None);
    }
    f
}

#[test]
fn do_not_publish_a_pin_reorder_or_changed_expectations() {
    let f = build_pair("interface");
    f.write(
        "v2/app/top.xum",
        &SOURCE.replace("in x:uint[8],in en:bit", "in en:bit,in x:uint[8]"),
    );
    let e = f.invoke(MIGRATE, Some("E_COMPAT"));
    assert!(e["message"].as_str().unwrap().contains("port_order"), "{e}");
    assert!(!f.0.join("installed").exists());
    // Both altered test and design pass on their own, but they no longer
    // establish the same contract.
    f.write(
        "v2/app/top.xum",
        &SOURCE.replace("en ? x : 0", "en ? 7 : 0"),
    );
    f.write("v2/app/pins.jsonl", &VECTOR.replace("\"y\":9", "\"y\":7"));
    f.invoke(&["project", "v2/app/xumi.toml", "--locked"], None);
    f.invoke(MIGRATE, Some("E_COMPAT"));
    assert!(!f.0.join("installed").exists());
    f.write("v2/app/pins.jsonl", VECTOR);
    let e = f.invoke(MIGRATE, Some("E_MISMATCH"));
    assert_eq!(e["diagnostic"]["event"]["actual"], 7);
    assert_eq!(e["diagnostic"]["event"]["expected"], 9);
    assert!(!f.0.join("installed").exists());
}

#[test]
fn do_not_copy_outside_an_explicit_root() {
    let f = build_pair("scope");
    let mut short = MIGRATE.to_vec();
    short[2] = "v1/app";
    short[3] = "v2/app";
    short[4] = "xumi.toml";
    f.invoke(&short, Some("E_INPUT"));
    short[4] = "../v1/app/xumi.toml";
    f.invoke(&short, Some("E_REQUEST"));
    assert!(!f.0.join("installed").exists());
}

#[cfg(target_os = "linux")]
#[test]
fn rollback_checks_standby_even_when_the_new_tree_is_broken() {
    let f = build_pair("rollback");
    let m = f.invoke(MIGRATE, None);
    assert_eq!(m["status"], "migrated");
    let install = f.0.join("installed");
    assert!(install.join("active/deps").is_dir());
    assert!(!install.join("active/deps/private").exists());
    f.invoke(MIGRATE, Some("E_OUTPUT"));
    let old = fs::read_to_string(f.0.join("v1/app/top.xum")).unwrap();
    let current = "installed/active/app/top.xum";
    let previous = "installed/standby/app/top.xum";
    f.write(current, "bad edit");
    f.write(previous, &format!("// same behavior, but edited\n{old}"));
    let undo = ["compat", "rollback", "installed"];
    f.invoke(&undo, Some("E_CHANGED"));
    assert_eq!(fs::read_to_string(f.0.join(current)).unwrap(), "bad edit");
    f.write(previous, &old);
    assert_eq!(f.invoke(&undo, None)["status"], "rolled_back");
    assert_eq!(fs::read_to_string(f.0.join(current)).unwrap(), old);
    assert_eq!(fs::read_to_string(f.0.join(previous)).unwrap(), "bad edit");
    f.invoke(
        &["project", "installed/active/app/xumi.toml", "--locked"],
        None,
    );
}

#[test]
fn task_input_renames_block_an_otherwise_valid_migration() {
    let f = build_pair("tasks");
    for root in ["v1", "v2"] {
        let manifest = format!("{root}/app/xumi.toml");
        let text = fs::read_to_string(f.0.join(&manifest)).unwrap();
        f.write(&manifest, &format!("extensions=[\"pkg\"]\n{text}"));
        let task = r#"schema=2
name="toolbox"
version="1.0.0"
[[tasks.emit.steps]]
tool="xumi"
args=["${input.source}", "--emit", "signature"]
stdout="pins.json"
"#;
        let task = if root == "v2" {
            task.replace("input.source", "input.top")
        } else {
            task.into()
        };
        f.write(&format!("{root}/app/pkg/package.toml"), &task);
        f.invoke(&["project", &manifest, "--write-lock"], None);
    }
    let err = f.invoke(MIGRATE, Some("E_COMPAT"));
    assert!(
        err["message"]
            .as_str()
            .unwrap()
            .contains("toolbox:emit task interface: references"),
        "{err}"
    );
    assert!(!f.0.join("installed").exists());
}
