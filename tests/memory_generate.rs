//! A checked bank inventory cannot replace behavioral replay: a wrong grant
//! or reversed byte mask may leave all logical RAM shapes unchanged.
#![cfg(feature = "native")]
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

const PLAN: &str = include_str!("../experiments/stage138/device/parallel.toml");
const GENERATE: &[&str] = &["memory", "generate", "table.toml", "--out", "bank"];

struct Project(PathBuf);
impl Project {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "xumi-memory-{}-{}",
            std::process::id(),
            std::thread::current().name().unwrap()
        ));
        fs::create_dir(&path).unwrap();
        fs::write(path.join("table.toml"), PLAN).unwrap();
        Self(path)
    }
    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .env_clear()
            .args(args)
            .output()
            .unwrap()
    }
    fn check(&self, args: &[&str]) -> Value {
        let out = self.run(args);
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        serde_json::from_slice(&out.stdout).unwrap()
    }
    fn reject(&self, args: &[&str], needle: &str) {
        let out = self.run(args);
        assert_eq!(out.status.code(), Some(1), "{out:?}");
        assert!(out.stdout.is_empty());
        let err = String::from_utf8_lossy(&out.stderr);
        assert!(err.contains(needle), "{err}");
    }
}
impl Drop for Project {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn verify_grants_masked_old_words_reset_and_post_reset_contents() {
    let work = Project::new();
    assert_eq!(work.check(GENERATE)["ram_bits"], 16384);
    let src = "bank/capture.xum";
    let contract = "bank/capture.json";
    assert_eq!(
        work.check(&["memory", src, "--check", contract])["checked"],
        4
    );
    let report = work.check(&["memory", src]);
    assert_eq!(report["shared_write_buses"].as_array().unwrap().len(), 2);
    fs::write(
        work.0.join("input.jsonl"),
        include_str!("../experiments/stage138/device/capture.jsonl"),
    )
    .unwrap();
    let out = work.run(&[src, "--events", "input.jsonl"]);
    assert!(out.status.success(), "{out:?}");
    let trace = String::from_utf8(out.stdout).unwrap();
    let summary: Value = serde_json::from_str(trace.lines().last().unwrap()).unwrap();
    assert_eq!(summary["checked"], 21);
    let check = [GENERATE, &["--check"]].concat();
    for file in [src, contract] {
        let path = work.0.join(file);
        let original = fs::read(&path).unwrap();
        fs::write(&path, "changed").unwrap();
        work.reject(&check, "E_MEMORY_PLAN: stale");
        work.reject(GENERATE, "new directory");
        assert_eq!(fs::read_to_string(&path).unwrap(), "changed");
        fs::write(&path, original).unwrap();
    }
    assert_eq!(work.check(&check)["status"], "checked");
}

#[test]
fn malformed_intent_cannot_publish_partial_files() {
    let work = Project::new();
    for (old, new, reason) in [
        ("read_width = 8", "read_width = 5", "nested multiples"),
        ("mask_grain = 8", "mask_grain = 3", "mask_grain"),
        ("mask_grain = 8", "mask_grain = 0", "positive"),
        ("writers = 2", "writers = 3", "writers"),
        ("depth = 256", "depth = 9223372036854775807", "E_LIMIT"),
        ("capture", "../../escape", "invalid module"),
        ("capture", "write", "invalid module"),
        ("readers", "copies", "unknown field"),
    ] {
        fs::write(work.0.join("table.toml"), PLAN.replace(old, new)).unwrap();
        work.reject(GENERATE, reason);
        assert!(!work.0.join("bank").exists());
    }
    // The narrow address is just the lane index in a one-row table.
    let single = PLAN
        .replace("256", "1")
        .replace("readers = 2", "readers = 1")
        .replace("parallel", "arbitrate");
    fs::write(work.0.join("table.toml"), single).unwrap();
    assert_eq!(work.check(GENERATE)["banks"], 1);
    assert_eq!(work.check(&["memory", "bank/capture.xum"])["ram_bits"], 16);
}

#[test]
fn one_wide_reader_does_not_double_the_width_of_the_write_bus() {
    let work = Project::new();
    let plan = PLAN
        .replace("depth = 256", "depth = 1")
        .replace("read_width = 8", "read_width = 600000")
        .replace("write_width = 16", "write_width = 300000")
        .replace("mask_grain = 8", "mask_grain = 300000")
        .replace("readers = 2", "readers = 1")
        .replace("parallel", "arbitrate");
    fs::write(work.0.join("table.toml"), plan).unwrap();
    assert_eq!(work.check(GENERATE)["ram_bits"], 600000);
}

#[test]
fn multiple_physical_banks_require_an_explicit_mapping_rule() {
    let work = Project::new();
    work.check(GENERATE);
    let profile = include_str!("../experiments/stage138/device/hx8k.toml");
    let cmd = [
        "mapping",
        "bank/capture.xum",
        "--target",
        "profile.toml",
        "--require",
        "ram",
        "--yosys",
        "absent-yosys",
        "--abc",
        "absent-abc",
        "--out",
        "mapped",
    ];
    for (text, reason) in [
        (profile.replace("bank_suffix = \".0.0\"", ""), "single RAM"),
        (profile.replace("version = 2", "version = 1"), "bank_suffix"),
        (profile.replace(".0.0", "?"), "bank_suffix"),
        (profile.to_owned(), "absent-yosys"),
    ] {
        fs::write(work.0.join("profile.toml"), text).unwrap();
        work.reject(&cmd, reason);
        assert!(!work.0.join("mapped").exists());
    }
}
