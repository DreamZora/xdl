//! The legacy declaration, line map and generated XDL are separate contracts.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

const AUDIO: &str = include_str!("../experiments/stage47c/AudioMode.json");
const QUEUE: &str = include_str!("../experiments/stage47c/QueueOp.json");

struct Work(PathBuf);

impl Work {
    fn new(case: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xdl enums {case} {}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
    fn write(&self, path: &str, content: &str) {
        fs::write(self.0.join(path), content).unwrap();
    }
    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xdl"))
            .env_clear()
            .current_dir(&self.0)
            .args(args)
            .output()
            .unwrap()
    }
    fn ok(&self, args: &[&str]) -> String {
        let out = self.run(args);
        assert!(out.status.success(), "{args:?}: {out:?}");
        String::from_utf8(out.stdout).unwrap()
    }
    fn simulate(&self, file: &str, count: usize) {
        let trace = self.ok(&[file, "--sim", "vectors"]);
        let summary: Value = serde_json::from_str(trace.lines().last().unwrap()).unwrap();
        assert_eq!(summary["status"], "ok");
        assert_eq!(summary["samples"], count);
        assert_eq!(summary["checked"], count);
    }
    fn reject(&self, args: &[&str], diagnostic: &str) {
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

#[test]
fn both_modes_decode_all_queue_events_and_reject_stale_products() {
    let dir = Work::new("queue");
    dir.write("spec", QUEUE);
    let vectors: String = [0, 1, 2, 0, 0, 0, 0, 3]
        .into_iter()
        .enumerate()
        .map(|(code, value)| {
            let invalid = u8::from(matches!(code, 0 | 3 | 5));
            let row = json!({"inputs":{"code":code},"expect":{"value":value,"invalid":invalid}});
            format!("{row}\n")
        })
        .collect();
    dir.write("vectors", &vectors);
    for compact in [false, true] {
        let mut args = vec!["enums", "spec"];
        if compact {
            args.push("--compact");
        }
        let source = dir.ok(&args);
        let map = dir.ok(&[&args[..], &["--map"]].concat());
        let trace: Value = serde_json::from_str(&map).unwrap();
        assert_eq!(trace["format"], "xdl.enum.v1");
        assert_eq!(trace["compact"].as_bool(), compact.then_some(true));
        let last = source.lines().count();
        let mut origins = vec!["/invalid/as", "/arms/0/value"];
        if compact {
            origins.extend(["/arms/0", "/members/Peek", "/members/Hold"]);
        }
        assert_eq!(trace["lines"][(last - 1).to_string()], json!(origins));
        dir.write("queue.xdl", &source);
        dir.write("map", &map);
        dir.simulate("queue.xdl", 8);

        args.extend(["--check", "queue.xdl", "map"]);
        assert!(dir.ok(&args).is_empty());
        dir.write("queue.xdl", &source.replace("== 2", "== 0"));
        dir.reject(&args, "E_STALE_SOURCE #");
        dir.write("queue.xdl", &source);
        dir.write("map", &map.replace("/members/Pop", "/members/Push"));
        dir.reject(&args, "E_STALE_MAP #");
        dir.write("map", &map);
        dir.write("spec", &format!("{QUEUE}\n"));
        dir.reject(&args, "E_STALE_MAP #");
        dir.write("spec", QUEUE);
        assert!(dir.ok(&args).is_empty());
    }
}

#[test]
fn preserve_member_order_and_reject_bad_declarations_at_their_pointer() {
    let dir = Work::new("members");
    for (bad, expected) in [
        (
            AUDIO.replace("\"Pass\": 1", "\"Pass\": 0"),
            "E_ENCODING #/members/Pass",
        ),
        (
            AUDIO.replace("\"Quiet\": 0", r#""Quiet":0,"Qu\u0069et":1"#),
            "E_DUP #",
        ),
        (
            AUDIO.replace("[\"Pass\"]", "[\"Pass\",\"Pass\"]"),
            "E_OVERLAP #/arms/1/when/1",
        ),
        (
            AUDIO.replace("[\"Pass\"]", "[\"Pause\"]"),
            "E_MEMBER #/arms/1/when/0",
        ),
        (
            AUDIO.replace("\"Pass\": 1", "\"Pass\": 1, \"Stop\": 3"),
            "E_MISSING #/arms",
        ),
        (
            AUDIO.replace("\"width\": 2", "\"width\": true"),
            "E_RANGE #/width",
        ),
        (AUDIO.replace("AudioMode", "module"), "E_NAME #/module"),
        (AUDIO.replace("\"invalid\"", "\"unknown\""), "E_SHAPE #"),
        (" ".repeat(65537), "E_SIZE #"),
        ("{".into(), "E_JSON #"),
    ] {
        dir.write("spec", &bad);
        dir.reject(&["enums", "spec"], expected);
    }
    dir.write("spec", AUDIO);
    let map = dir.ok(&["enums", "spec", "--compact", "--map"]);
    let trace: Value = serde_json::from_str(&map).unwrap();
    assert_eq!(
        trace["lines"]["3"],
        json!([
            "/invalid/value",
            "/arms/0",
            "/arms/1",
            "/arms/2",
            "/members/Quiet",
            "/members/Pass",
            "/members/Reverse"
        ])
    );
}

#[test]
fn compact_sparse_codes_use_the_full_unsigned_domain_without_enumerating_it() {
    let dir = Work::new("wide");
    let spec = json!({
        "version":1, "module":"Wide", "width":64, "result_width":64,
        "members":{"Top":u64::MAX}, "arms":[{"when":["Top"],"value":u64::MAX}],
        "invalid":{"value":0}
    });
    dir.write("spec", &spec.to_string());
    let source = dir.ok(&["enums", "spec", "--compact"]);
    dir.write("wide.xdl", &source);
    dir.write("vectors", concat!(
        "{\"inputs\":{\"code\":18446744073709551615},\"expect\":{\"value\":18446744073709551615,\"invalid\":0}}\n",
        "{\"inputs\":{\"code\":0},\"expect\":{\"value\":0,\"invalid\":1}}\n"
    ));
    dir.simulate("wide.xdl", 2);
}
