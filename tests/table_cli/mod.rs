use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

pub struct Work(PathBuf);

impl Work {
    pub fn new(case: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xumi table {case} {}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
    pub fn write(&self, path: &str, content: &str) {
        fs::write(self.0.join(path), content).unwrap();
    }
    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args(args)
            .output()
            .unwrap()
    }
    pub fn ok(&self, args: &[&str]) -> String {
        let out = self.run(args);
        assert!(out.status.success(), "{args:?}: {out:?}");
        String::from_utf8(out.stdout).unwrap()
    }
    pub fn simulate(&self, file: &str, count: usize) {
        let trace = self.ok(&[file, "--sim", "vectors"]);
        let summary: Value = serde_json::from_str(trace.lines().last().unwrap()).unwrap();
        assert_eq!(summary["status"], "ok");
        assert_eq!(summary["samples"], count);
        assert_eq!(summary["checked"], count);
    }
    pub fn reject(&self, args: &[&str], diagnostic: &str) {
        let out = self.run(args);
        assert_eq!(out.status.code(), Some(1), "{args:?}: {out:?}");
        assert!(out.stdout.is_empty());
        assert!(
            String::from_utf8_lossy(&out.stderr).contains(diagnostic),
            "{diagnostic}: {out:?}"
        );
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}
