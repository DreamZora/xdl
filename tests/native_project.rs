//! Exercise the native CLI on the original pre-existing lock and hardware.
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

const APP: &str = "experiments/stage14/xumi.toml";

struct Workspace(PathBuf);
impl Workspace {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi project {name} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let project = Self(dir);
        for file in [
            APP,
            "experiments/stage14/xumi.lock",
            "experiments/stage14/serial.toml",
            "experiments/stage14/grant.toml",
            "experiments/stage14/queue.toml",
            "examples/round_robin/Grant.xum",
            "examples/round_robin/RoundRobinTx.xum",
            "examples/round_robin/board.xumt",
            "examples/round_robin/first.jsonl",
            "examples/fifo2/next.xum",
            "examples/uart/UartTx.xum",
        ] {
            let dest = project.0.join(file);
            fs::create_dir_all(dest.parent().unwrap()).unwrap();
            fs::copy(file, dest).unwrap();
        }
        project
    }

    fn run(&self, args: &[&str], error: Option<&str>) -> Value {
        let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args(["project", APP, "--cache", "cache"])
            .args(args)
            .output()
            .unwrap();
        if let Some(code) = error {
            assert_eq!(out.status.code(), Some(1), "{out:?}");
            assert!(out.stdout.is_empty());
            let msg: Value = serde_json::from_slice(&out.stderr).unwrap();
            assert_eq!(msg["code"], code, "{msg}");
            msg
        } else {
            assert!(out.status.success(), "{out:?}");
            assert!(out.stderr.is_empty());
            serde_json::from_slice(&out.stdout).unwrap()
        }
    }
}

impl Drop for Workspace {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn selected_unit_excludes_unfinished_parent_and_cannot_publish_its_lock() {
    let work = Workspace::new("select");
    let top = Path::new("examples/round_robin/RoundRobinTx.xum");
    fs::write(work.0.join(top), "unfinished").unwrap();
    let result = work.run(&["--unit", "serial"], None);
    assert_eq!(
        result["units"]
            .as_object()
            .unwrap()
            .keys()
            .collect::<Vec<_>>(),
        ["queue", "serial"]
    );
    assert_eq!(result["design"]["module"], "UartTx");
    work.run(&["--unit", "serial", "--write-lock"], Some("E_LOCK"));
    fs::copy(top, work.0.join(top)).unwrap();
    let report = work.run(&["--locked"], None);
    let units = &report["units"];
    assert_eq!(units["queue"]["state"], "reused");
    assert_eq!(units["serial"]["state"], "reused");
    assert_eq!(units["@root"]["traces"]["first"]["checked"], 35);

    // Queue is still in the link graph through serial. The root may not use
    // it without a direct dependency, even with matching cached children.
    let source = fs::read_to_string(APP).unwrap();
    let edited = source
        .lines()
        .filter(|s| !s.starts_with("queue ="))
        .collect::<Vec<_>>()
        .join("\n");
    fs::write(work.0.join(APP), edited).unwrap();
    let error = work.run(&["--write-lock"], Some("E_VISIBILITY"));
    assert_eq!(error["provider"], "queue");
}

#[test]
fn replay_failure_preserves_lock_and_cache_and_reports_first_difference() {
    let work = Workspace::new("rollback");
    let first = work.run(&[], None);
    let lock = work.0.join(APP).with_extension("lock");
    let old = fs::read(&lock).unwrap();
    let cache = work.0.join("cache");
    let file = work.0.join("examples/round_robin/Grant.xum");
    let grant = fs::read_to_string(&file).unwrap();
    fs::write(
        &file,
        grant.replace("!valid_a | prefer_b", "!valid_a | !prefer_b"),
    )
    .unwrap();
    assert_eq!(
        work.run(&[], Some("E_LOCK"))["changed"],
        json!([
            "packages",
            "grant",
            "sha256",
            "../../examples/round_robin/Grant.xum"
        ])
    );
    let mismatch = work.run(&["--write-lock"], Some("E_MISMATCH"));
    assert_eq!(mismatch["test"], "first");
    assert_eq!(
        mismatch["diagnostic"]["secondary"],
        json!({"file":"../../examples/round_robin/first.jsonl","line":9,"column":1,"end_column":253})
    );
    let event = &mismatch["diagnostic"]["event"];
    assert_eq!(event["index"], 9);
    assert_eq!(event["phase"], "after");
    assert_eq!(event["signal"], "source_b");
    assert_eq!(event["expected"], 0);
    assert_eq!(event["actual"], 1);
    assert_eq!(fs::read(&lock).unwrap(), old);
    assert_eq!(fs::read_dir(&cache).unwrap().count(), 4);

    fs::write(file, grant).unwrap();
    let key = first["units"]["serial"]["key"].as_str().unwrap();
    let entry = cache.join(format!("{key}.json"));
    let mut stale: Value = serde_json::from_slice(&fs::read(&entry).unwrap()).unwrap();
    stale["result"]["artifacts"]["sv"] = "stale".into();
    fs::write(&entry, stale.to_string()).unwrap();
    work.run(&[], Some("E_CACHE"));
    fs::write(&entry, "[]").unwrap();
    work.run(&[], Some("E_CACHE"));
    fs::remove_file(entry).unwrap();
    let repaired = work.run(&["--locked"], None);
    assert_eq!(repaired["units"]["serial"]["state"], "rebuilt");
    assert_eq!(repaired["units"]["@root"]["state"], "reused");
    assert_eq!(
        repaired["units"]["@root"]["sha256"],
        first["units"]["@root"]["sha256"]
    );
}

#[test]
fn cycles_pins_and_incomplete_traces_cannot_be_accepted() {
    let work = Workspace::new("reject");
    let serial = work.0.join("experiments/stage14/serial.toml");
    let old = fs::read_to_string(&serial).unwrap();
    fs::write(&serial, old.replace("queue.toml", "serial.toml")).unwrap();
    work.run(&["--write-lock"], Some("E_CYCLE"));
    fs::write(
        &serial,
        old.replace("version = \"1.0.0\" }", "version = \"2.0.0\" }"),
    )
    .unwrap();
    work.run(&["--write-lock"], Some("E_PACKAGE"));
    fs::write(serial, old).unwrap();
    let path = work.0.join("examples/round_robin/first.jsonl");
    let text = fs::read_to_string(&path).unwrap();
    let mut row: Value = serde_json::from_str(text.lines().next().unwrap()).unwrap();
    row.as_object_mut().unwrap().remove("expect");
    fs::write(path, row.to_string()).unwrap();
    work.run(&[], Some("E_TRACE"));
    assert!(!work.0.join("cache").exists());
}
