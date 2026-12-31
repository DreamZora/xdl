//! Trusted process records must not turn tool failures into hardware failures.
#![cfg(target_os = "linux")]

use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Project(PathBuf);

impl Project {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi process {name} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn command(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .env_clear()
            .arg("process")
            .args(args)
            .output()
            .unwrap()
    }
    fn report(&self, args: &[&str], status: &str) -> Value {
        let output = self.command(args);
        assert_eq!(
            output.status.code(),
            Some(i32::from(status != "ok")),
            "{args:?}: {output:?}"
        );
        assert!(output.stderr.is_empty(), "{args:?}: {output:?}");
        let value: Value = serde_json::from_slice(&output.stdout).unwrap();
        assert_eq!(value["status"], status, "{value}");
        value
    }
    fn run(&self, args: &[&str], status: &str) -> Value {
        self.report(
            &[&["run", "--records", "records"][..], args].concat(),
            status,
        )
    }
    fn reject(&self, args: &[&str], reason: &str) {
        let output = self.command(args);
        assert_eq!(output.status.code(), Some(1), "{output:?}");
        assert!(output.stdout.is_empty());
        assert!(
            String::from_utf8_lossy(&output.stderr).contains(reason),
            "{output:?}"
        );
    }
}

impl Drop for Project {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn diagnostic_missing_output_and_pin_mismatch_are_distinct() {
    let project = Project::new("diagnostic");
    let shell = ["--", "/bin/sh", "-c"];
    for line in [
        "ERROR: tb.v:12: mismatch",
        "probe.v:4:5: FATAL: missing clock",
        " design.il:7: syntax error",
        "%Error-WIDTH: invalid",
    ] {
        let result = project.run(
            &[&shell[..], &[&format!("echo '{line}'; echo PASS")]].concat(),
            "diagnostic",
        );
        assert_eq!(result["returncode"], 0);
        assert_eq!(result["diagnostic"], line);
    }
    project.run(
        &["--", "/bin/sh", "-c", "echo 'Warning: zero errors'"],
        "ok",
    );
    fs::write(project.0.join("report"), "old").unwrap();
    for script in [":", ": >report", "/bin/ln -s ../request.json report"] {
        let out = project.run(
            &["--output", "report", "--", "/bin/sh", "-c", script],
            "missing_output",
        );
        assert_eq!(out["missing"], json!(["report"]));
        project.reject(
            &["publish", out["record"].as_str().unwrap(), "out"],
            "missing_output",
        );
        assert!(!project.0.join("out").exists());
    }
    assert_eq!(fs::read(project.0.join("report")).unwrap(), b"old");
    let bad = project.run(
        &[
            "--expected-stdout",
            "PASS 3",
            "--",
            "/bin/sh",
            "-c",
            "echo FAIL 2 after 1 0",
        ],
        "invalid_output",
    );
    assert_eq!(
        bad["stdout_mismatch"],
        json!({"expected":"PASS 3","actual":"FAIL 2 after 1 0"})
    );
    assert_eq!(bad["returncode"], 0);
    project.run(
        &["--expected-stdout", "PASS", "--", "/bin/sh", "-c", ":"],
        "missing_output",
    );
    project.run(&["--", "missing"], "launch_error");
    let unavailable = project.run(
        &[
            "--runtime-file",
            "missing.vpi",
            "--",
            "/bin/sh",
            "-c",
            "echo unexpected",
        ],
        "dependency_error",
    );
    assert!(unavailable["returncode"].is_null());
    assert_eq!(
        unavailable["dependency_errors"],
        json!([project.0.join("missing.vpi")])
    );
}

#[test]
fn interruption_and_orphan_cleanup_do_not_confuse_exit_codes() {
    let project = Project::new("signal");
    let out = project.run(&["--", "/bin/sh", "-c", "exit 139"], "exit_error");
    assert_eq!(out["returncode"], 139);
    assert!(out["signal"].is_null());
    let out = project.run(&["--", "/bin/sh", "-c", "kill -TERM $$"], "signal");
    assert_eq!(out["signal"], 15);
    assert_eq!(out["returncode"], -15);
    let out = project.run(
        &["--", "/bin/sh", "-c", "kill -INT $PPID; exec /bin/sleep 30"],
        "cancelled",
    );
    assert_eq!(out["cancelled"], 2);
    let out = project.run(&["--", "/bin/sh", "-c", "/bin/sleep 30 &"], "orphan");
    for pid in out["orphan_pids"].as_array().unwrap() {
        assert!(!PathBuf::from(format!("/proc/{pid}")).exists());
    }
}

#[test]
fn replay_uses_original_input_and_only_validated_outputs_can_be_published() {
    let project = Project::new("replay");
    let root = &project.0;
    fs::write(root.join("a file"), "known\n").unwrap();
    fs::write(root.join("plugin"), "v1").unwrap();
    let out = project.run(
        &[
            "--input",
            "a file",
            "--output",
            "result",
            "--runtime-file",
            "plugin",
            "--timeout",
            "0.02",
            "--sample-resources",
            "--expected-stdout",
            "PASS",
            "--",
            "/bin/sh",
            "-c",
            "/bin/sleep .1; read x <'a file'; echo \"$x\" >result; echo PASS",
        ],
        "timeout",
    );
    let old = out["record"].as_str().unwrap();
    fs::write(root.join("a file"), "live changes").unwrap();
    let out = project.report(&["replay", old, "--timeout", "5"], "ok");
    assert!(out["resources"]["samples"].as_u64().unwrap() > 0);
    assert!(out["resources"]["peak_rss_kib"].as_i64().unwrap() > 0);
    let new = out["record"].as_str().unwrap();
    assert_ne!(old, new);
    let request: Value =
        serde_json::from_slice(&fs::read(root.join(new).join("request.json")).unwrap()).unwrap();
    assert_eq!(request["replay_of"], old);
    project.report(&["verify", new], "ok");
    project.report(&["publish", new, "delivery"], "ok");
    assert_eq!(fs::read(root.join("delivery/result")).unwrap(), b"known\n");
    project.reject(&["publish", new, "delivery"], "delivery");
    fs::write(root.join(new).join("work/result"), "modified").unwrap();
    project.reject(&["publish", new, "delivery2"], "output changed");
    assert!(!root.join("delivery2").exists());
    fs::write(root.join("plugin"), "v2").unwrap();
    project.reject(&["replay", old], "runtime dependency changed");
    fs::write(root.join(old).join("inputs/a file"), "damaged").unwrap();
    project.reject(&["replay", old], "input changed");
    fs::write(root.join(new).join("stdout"), "forged").unwrap();
    project.reject(&["verify", new], "evidence changed");
}

#[test]
fn file_validation_precedes_launch() {
    let project = Project::new("files");
    for name in [".", "..", "../bad", "sub/file", "/absolute", ""] {
        project.reject(
            &[
                "run",
                "--records",
                "records",
                "--input",
                name,
                "--",
                "/bin/sh",
            ],
            "distinct local",
        );
    }
    project.reject(
        &[
            "run",
            "--records",
            "records",
            "--input",
            "f",
            "--output",
            "f",
            "--",
            "/bin/sh",
        ],
        "distinct local",
    );
    project.reject(
        &[
            "run",
            "--records",
            "records",
            "--timeout",
            "nan",
            "--",
            "/bin/sh",
        ],
        "positive finite timeout",
    );
    assert!(!project.0.join("records").exists());
}
