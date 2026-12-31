//! Project targets supply model libraries and lock transitive data, not commands.
use serde_json::{json, Value};
use std::fs;
use std::path::Path;
use std::process::Command;

fn project(dir: &Path, flag: &str, error: Option<&str>) -> Value {
    let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(dir)
        .args(["project", "xumi.toml", flag])
        .output()
        .unwrap();
    if let Some(code) = error {
        assert_eq!(out.status.code(), Some(1), "{out:?}");
        assert!(out.stdout.is_empty());
        let message: Value = serde_json::from_slice(&out.stderr).unwrap();
        assert_eq!(message["code"], code, "{message}");
        message
    } else {
        assert!(out.status.success(), "{out:?}");
        serde_json::from_slice(&out.stdout).unwrap()
    }
}

#[test]
fn relocated_target_locks_support_files_and_replays_the_primitive_model() {
    let demo = Path::new("examples/targets");
    let inputs = project(demo, "--inputs", None);
    let target = &inputs["lock"]["target"];
    assert_eq!(
        target["selected"],
        json!({
            "device":"synthetic-slow", "primitive":"demo-buffer", "toolchain":"demo-opensta"
        })
    );
    let packages = &target["packages"];
    assert_eq!(packages["demo-buffer"]["libs"], json!(["Buffer.xum"]));
    assert_eq!(packages["family"]["requires"], json!({"views":"1.0.0"}));
    assert_eq!(packages["views"]["files"]["A"]["path"], "slow.lib");
    let tool = &packages["demo-opensta"]["files"];
    assert_eq!(tool["script"]["path"], "paths.tcl");
    assert_eq!(tool["mapping"]["path"], "buffer_map.v");

    let root = std::env::temp_dir().join(format!("xumi target {}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let copy = root.join(demo);
    fs::create_dir_all(&copy).unwrap();
    for file in inputs["inputs"]["@root"]["sha256"]
        .as_object()
        .unwrap()
        .keys()
    {
        let dest = copy.join(file);
        fs::create_dir_all(dest.parent().unwrap()).unwrap();
        fs::copy(demo.join(file), dest).unwrap();
    }
    let report = project(&copy, "--write-lock", None);
    assert_eq!(report["units"]["@root"]["traces"]["both"]["checked"], 2);
    let lock = fs::read(copy.join("xumi.lock")).unwrap();
    assert_eq!(
        serde_json::from_slice::<Value>(&lock).unwrap(),
        inputs["lock"]
    );

    fs::write(copy.join("slow.lib"), "edited transitive view").unwrap();
    let stale = project(&copy, "--locked", Some("E_LOCK"));
    assert_eq!(
        stale["changed"],
        json!(["target", "packages", "views", "files", "A", "sha256"])
    );
    fs::copy(demo.join("slow.lib"), copy.join("slow.lib")).unwrap();

    let path = copy.join("slow.toml");
    let original = fs::read_to_string(&path).unwrap();
    for (before, after, expected) in [
        ("family.toml", "slow.toml", "cycle"),
        (
            "version = \"1.0.0\" }",
            "version = \"2.0.0\" }",
            "family@2.0.0",
        ),
        ("device", "primitive", "expected device"),
        ("speed = \"A\"", "speed = [nan]", "JSON-compatible"),
    ] {
        fs::write(&path, original.replace(before, after)).unwrap();
        let error = project(&copy, "--write-lock", Some("E_INPUT"));
        assert!(
            error["message"].as_str().unwrap().contains(expected),
            "{error}"
        );
        assert_eq!(fs::read(copy.join("xumi.lock")).unwrap(), lock);
    }
    fs::write(path, original).unwrap();
    assert_eq!(project(&copy, "--locked", None), report);
    fs::remove_dir_all(root).unwrap();
}
