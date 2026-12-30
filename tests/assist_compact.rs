//! A display limit never changes which pins, tests or budgets are checked.
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Work(PathBuf);
impl Work {
    fn new(task: &str) -> Self {
        let path = std::env::temp_dir().join(format!("review {task} {}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn write(&self, name: &str, text: &str) -> String {
        let path = self.0.join(name);
        fs::write(&path, text).unwrap();
        path.to_str().unwrap().to_owned()
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn assist(code: i32, args: &[&str]) -> Value {
    let out = Command::new(env!("CARGO_BIN_EXE_xdl"))
        .arg("assist")
        .args(args)
        .output()
        .unwrap();
    assert_eq!(
        out.status.code(),
        Some(code),
        "{}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap()
}

#[cfg(all(feature = "named-data", feature = "static-generate"))]
#[test]
fn fused_array_views_keep_their_own_driver_lines() {
    let w = Work::new("views");
    let plan = w.write(
        "plan.json",
        r#"{"tests":[{"name":"reset","sim":"sample.jsonl"}]}"#,
    );
    w.write(
        "sample.jsonl",
        r#"{"inputs":{"rst":1,"take":0,"a":1,"b":2,"mask":0},"expect":{"q":0,"carry":0}}"#,
    );
    let result = assist(
        0,
        &[
            "experiments/stage144/Trial.xdl",
            "-P",
            "N=4",
            "--review",
            &plan,
            "--path",
            "row$gen$2",
        ],
    );
    let context = &result["review"]["context"];
    assert_eq!(context["signals"]["Trial.row$gen$2"]["array_view"], true);
    assert!(context["lines"]
        .as_array()
        .unwrap()
        .iter()
        .any(|row| row["text"].as_str().unwrap().contains("array_set(row[i]")));
}
