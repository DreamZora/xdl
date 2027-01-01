//! Editor selection follows the same configuration as project delivery, but
//! opening a live workspace must still allow unsaved source repairs.
mod editor_client;

use editor_client::Client;
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::process::{Command, Output, Stdio};

const MANIFEST: &str = "examples/mapping/xumi.toml";

fn command(args: &[&str]) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.env_clear().args(args);
    cmd
}

fn report(out: Output) -> Value {
    assert!(out.status.success(), "{out:?}");
    serde_json::from_slice(&out.stdout).unwrap()
}

fn preview(name: &str, baseline: &Value) -> Output {
    let mut child = command(&[
        "editor",
        "edit",
        "--project",
        MANIFEST,
        "--config",
        name,
        "-",
    ])
    .stdin(Stdio::piped())
    .stdout(Stdio::piped())
    .stderr(Stdio::piped())
    .spawn()
    .unwrap();
    let request = json!({"baseline":baseline,"edits":[
        {"op":"parameter","instance":"TraceTop.right","name":"STEP","value":"2"}
    ]});
    writeln!(child.stdin.take().unwrap(), "{request}").unwrap();
    child.wait_with_output().unwrap()
}

#[test]
fn same_sources_do_not_make_edit_snapshots_interchangeable() {
    let root = ["editor", "edit", "--project", MANIFEST];
    let snapshot = |name: &str| {
        report(command(&root).args(["--config", name]).output().unwrap())["snapshot"].clone()
    };
    let base = report(command(&root).output().unwrap());
    let shared = snapshot("shared");
    let split = snapshot("split");
    assert_ne!(base["snapshot"], shared);
    assert_ne!(shared, split);
    let stale = preview("split", &shared);
    assert_eq!(stale.status.code(), Some(2));
    assert!(stale.stdout.is_empty());
    assert!(String::from_utf8_lossy(&stale.stderr).contains("E_STALE"));

    for (name, pin, previous) in [("split", split, "3"), ("shared", shared, "1")] {
        let flags = ["--config", name, "--plan"];
        let editor = report(command(&root).args(flags).output().unwrap());
        let project = report(
            command(&["project", MANIFEST])
                .args(flags)
                .output()
                .unwrap(),
        );
        assert_eq!(editor, project);
        assert_eq!(editor["config"], name);
        assert_eq!(editor["design"]["timing"].as_array().unwrap().len(), 2);
        let draft = report(preview(name, &pin));
        let changes = draft["diff"]["changes"].as_array().unwrap();
        let step = changes
            .iter()
            .find(|item| item["path"] == "TraceTop.right.STEP")
            .unwrap();
        assert_eq!(step["old"]["value"], previous);
        assert_eq!(step["new"]["value"], "2");
        assert!(!changes
            .iter()
            .any(|item| item["path"] == "TraceTop.left.STEP"));
        assert_eq!(snapshot(name), pin);
    }
    for args in [
        &["editor", "edit", "--config", "split"][..],
        &[
            "editor",
            "edit",
            "--project",
            MANIFEST,
            "--config",
            "unknown",
        ],
        &["editor", "edit", "--project", MANIFEST, "--plan", "-"],
    ] {
        let out = command(args).output().unwrap();
        assert_eq!(out.status.code(), Some(2));
        assert!(out.stdout.is_empty());
    }
}

#[test]
fn selected_width_applies_to_unsaved_repairs_and_checked_formatting() {
    let dir = std::env::temp_dir().join(format!("xumi-editor-config-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let manifest = dir.join("xumi.toml");
    let input = dir.join("top.xum");
    fs::write(
        &manifest,
        "version=1\ntop='top'\nsource='top.xum'\n[[config]]\nname='wide'\nparams={W=7}\n",
    )
    .unwrap();
    let source = "module top[W:pos=2](in d:uint[W], out q:bit){drive q=bit_at(d,6)}";
    fs::write(&input, format!("import missing.cells as C\n{source}")).unwrap();

    let project = ["--project", manifest.to_str().unwrap(), "--config", "wide"];
    let mut client = Client::start(&project);
    let uri = format!("file://{}", input.display());
    client.open(&uri, source);
    let packet = client.receive();
    assert_eq!(packet["params"]["diagnostics"], json!([]), "{packet}");
    let response = client.request(
        "xumi/hardwareBaseline",
        json!({"textDocument":{"uri":uri,"version":1}}),
    );
    assert!(response["result"]["baseline"].is_string(), "{response}");
    client.shutdown();

    fs::write(&input, source).unwrap();
    let fmt = ["editor", "fmt", "--write", input.to_str().unwrap()];
    let bad = command(&fmt).args(&project[..2]).output().unwrap();
    assert_eq!(bad.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&bad.stderr).contains("E_RANGE"));
    assert_eq!(fs::read_to_string(&input).unwrap(), source);
    let good = command(&fmt).args(project).output().unwrap();
    assert!(good.status.success(), "{good:?}");
    assert!(fs::read_to_string(&input)
        .unwrap()
        .contains("drive q = bit_at(d, 6)"));
    fs::remove_dir_all(dir).unwrap();
}
