//! An external client negotiates the interfaces it actually consumes.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Fixture(PathBuf);

impl Fixture {
    fn new(name: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xdl compat {name} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        Self(root)
    }

    fn write(&self, file: &str, text: &str) {
        let path = self.0.join(file);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }

    fn invoke(&self, args: &[&str], code: Option<&str>) -> Value {
        let output = Command::new(env!("CARGO_BIN_EXE_xdl"))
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
tool="xdl"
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
