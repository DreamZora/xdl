//! Exercise the generator through the same executable that consumes its Xumi.
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

const PANEL: &str = include_str!("../experiments/stage123/panel.toml");
const TABLE: &str = "panel 表.toml";
const GENERATE: &[&str] = &["regmap", TABLE, "--out", "reg build"];

struct Project(PathBuf);

impl Project {
    fn new(label: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xumi-regmap-{label}-{}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args(args)
            .output()
            .unwrap()
    }

    fn reject(&self, args: &[&str], msg: &str) {
        let out = self.run(args);
        let err = String::from_utf8(out.stderr).unwrap();
        assert_eq!(out.status.code(), Some(1), "{err}");
        assert!(out.stdout.is_empty());
        assert!(err.starts_with("E_REGMAP:") && err.contains(msg), "{err}");
    }

    fn generate(&self, text: &str, n: usize) {
        fs::write(self.0.join(TABLE), text).unwrap();
        let out = self.run(GENERATE);
        assert!(out.status.success() && out.stdout.is_empty(), "{out:?}");
        let out = self.run(&["reg build/panel.xum", "--sim", "reg build/panel.jsonl"]);
        assert!(out.status.success(), "{out:?}");
        let trace = String::from_utf8(out.stdout).unwrap();
        let end: Value = serde_json::from_str(trace.lines().last().unwrap()).unwrap();
        assert_eq!(end["checked"], n);
        assert_eq!(end["samples"], n);
    }
}

impl Drop for Project {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn validate_whole_table_before_creating_the_destination() {
    let project = Project::new("invalid");
    for (old, new, expected) in [
        ("panel", "sync", "reserved Xumi name"),
        ("gain", "x__y", "identifier"),
        ("gain", "pending", "already used by register[0]"),
        ("0x04", "0x00", "overlaps register[0]"),
        ("0x04", "0x01", "not word aligned"),
        ("0x04", "-4", "register[1].offset"),
        ("0x04", "0x100000000", "register[1].offset"),
        ("\"rw\"", "\"write\"", "register[0].access"),
        ("\"rw\"", "\"ro\"", "live input"),
        ("width = 12", "widht = 12", "unknown key(s): widht"),
        ("width = 12", "width = 33", "register[0].width"),
        ("width = 12", "width = true", "register[0].width"),
        ("width = 12", "width = 0", "register[0].width"),
        ("0x123", "0x1000", "register[0].reset"),
        ("width = 8", "width = 8\nwidth = 9", "duplicate key"),
    ] {
        fs::write(project.0.join(TABLE), PANEL.replacen(old, new, 1)).unwrap();
        project.reject(GENERATE, expected);
        assert!(!project.0.join("reg build").exists());
    }
    project.generate(PANEL, 20);
}

#[test]
fn software_and_stalled_commands_preserve_side_effects() {
    let project = Project::new("panel");
    let dir = project.0.join("reg build");
    fs::create_dir(&dir).unwrap();
    project.generate(PANEL, 20);
    for name in ["panel.h", "panel.rs"] {
        let api = fs::read_to_string(dir.join(name)).unwrap();
        for expected in ["write_gain", "read_version", "clear_pending", "take_errors"] {
            assert!(api.contains(expected));
        }
        for forbidden in [
            "write_version",
            "write_pending",
            "read_errors",
            "write_errors",
        ] {
            assert!(!api.contains(forbidden));
        }
    }
    let manual = fs::read_to_string(dir.join("panel.md")).unwrap();
    assert!(manual
        .contains("| 0x00000008 | pending | 12 | W1C | 0x00000fff | 0x00000000 | set_pending |"));
    let samples = fs::read_to_string(dir.join("panel.jsonl")).unwrap();
    let rows: Vec<Value> = samples
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
        .collect();
    let mut stalls = 0;
    for pair in rows.windows(2).filter(|p| p[0]["inputs"]["ready"] == 0) {
        stalls += 1;
        for pin in ["req", "wr", "addr", "wdata", "wstrb"] {
            assert_eq!(pair[0]["inputs"][pin], pair[1]["inputs"][pin], "{pin}");
        }
        assert_eq!(pair[0]["expect"]["ack"], 0);
        assert_eq!(pair[1]["expect"]["ack"], 1);
    }
    assert_eq!(stalls, 2);
    project.reject(GENERATE, "empty output directory");
    assert_eq!(dir.read_dir().unwrap().count(), 5);
    assert_eq!(
        fs::read_to_string(dir.join("panel.jsonl")).unwrap(),
        samples
    );
}

#[test]
fn read_mux_does_not_shadow_memory_keywords() {
    let project = Project::new("keyword");
    let mut table = String::from("module = 'panel'\n");
    for (i, name) in ["old", "now", "new", "reset", "old_data"]
        .iter()
        .enumerate()
    {
        table.push_str(&format!(
            "[[register]]\nname = '{name}'\naccess = 'ro'\noffset = {}\n",
            4 * i
        ));
    }
    project.generate(&table, 22);
}

#[cfg(unix)]
#[test]
fn refuse_output_links_including_dangling_links_and_trailing_slashes() {
    let project = Project::new("link");
    fs::write(project.0.join(TABLE), PANEL).unwrap();
    let real = project.0.join("real");
    std::os::unix::fs::symlink(&real, project.0.join("reg build")).unwrap();
    project.reject(GENERATE, "empty output directory");
    assert!(!real.exists());
    fs::create_dir(&real).unwrap();
    project.reject(
        &["regmap", TABLE, "--out=reg build/"],
        "empty output directory",
    );
    assert_eq!(real.read_dir().unwrap().count(), 0);
}
