//! Selected configuration: compare against independent pin expectations,
//! the ordinary source CLI and the existing fixed-export wire contract.
use serde_json::{json, Value};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Command, Output, Stdio};

struct Work(PathBuf);

impl Work {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi delivery {name} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    fn trace(name: &str) -> Self {
        let work = Self::new(name);
        for file in [
            "TraceTop.xum",
            "TraceLane.xum",
            "xumi.toml",
            "board.xumt",
            "right.xumt",
            "shared.jsonl",
            "split.jsonl",
        ] {
            fs::copy(format!("examples/mapping/{file}"), work.0.join(file)).unwrap();
        }
        work
    }

    fn command(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0).env_clear();
        cmd
    }

    fn run(&self, args: &str, error: Option<&str>) -> Output {
        let out = self
            .command()
            .args(args.split_whitespace())
            .output()
            .unwrap();
        let err = String::from_utf8_lossy(&out.stderr);
        if let Some(code) = error {
            assert_eq!(out.status.code(), Some(1), "{args}: {err}");
            assert!(out.stdout.is_empty() && err.contains(code), "{args}: {err}");
        } else {
            assert!(out.status.success() && err.is_empty(), "{args}: {err}");
        }
        out
    }

    fn json(&self, args: &str) -> Value {
        serde_json::from_slice(&self.run(args, None).stdout).unwrap()
    }

    fn write(&self, path: &str, value: impl AsRef<[u8]>) {
        fs::write(self.0.join(path), value).unwrap();
    }

    fn read(&self, path: &str) -> String {
        fs::read_to_string(self.0.join(path)).unwrap()
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn one_selection_drives_the_tests_rtl_maps_and_fixed_export() {
    let w = Work::trace("full");
    let source =
        "TraceTop.xum --lib TraceLane.xum --timing board.xumt --timing right.xumt -P RIGHT_STEP=3";
    let project = "project xumi.toml --config split";
    let plan = w.json(&format!("{project} --plan"));
    assert_eq!(plan["status"], "not_run");
    assert_eq!(plan["config"], "split");
    assert_eq!(plan["design"]["params"]["RIGHT_STEP"], 3);
    assert!(plan["inputs"]["@root"]["sha256"]["split.jsonl"].is_string());
    assert!(plan["inputs"]["@root"]["sha256"]
        .get("shared.jsonl")
        .is_none());
    for field in ["inputs", "lock", "design"] {
        assert_eq!(plan[field], w.json(&format!("{project} --inputs"))[field]);
    }
    let dual = w.run(&format!("{source} --emit map"), None).stdout;
    assert_eq!(w.run(&format!("{project} --emit map"), None).stdout, dual);
    let netmap = w.run(&format!("{source} --emit netmap"), None).stdout;
    assert_eq!(
        w.run(&format!("{project} --emit netmap"), None).stdout,
        netmap
    );
    w.write("netmap", netmap);
    let map: Value = serde_json::from_slice(&dual).unwrap();
    assert_eq!(map["timing_files"].as_array().unwrap().len(), 2);
    assert_eq!(map["paths"]["TraceTop.left"], "TraceLane$STEP$1");
    assert_eq!(map["paths"]["TraceTop.right"], "TraceLane$STEP$3");
    for target in ["v", "sv"] {
        let path = format!("top.{target}");
        let receipt = w.json(&format!(
            "{project} --summary --emit {target} --map -o {path}"
        ));
        assert_eq!(receipt["identity"], plan["identity"]);
        assert_eq!(receipt["checked"], 7);
        assert_eq!(receipt["after_values"], 28);
        let rtl = w.run(&format!("{source} --emit {target}"), None).stdout;
        assert_eq!(w.read(&path).as_bytes(), rtl);
        let single: Value = serde_json::from_str(&w.read(&format!("{path}.map.json"))).unwrap();
        assert_eq!(single["target"], target);
        assert_eq!(single["outputs"][target], map["outputs"][target]);
        let verify = format!("--verify-map {path}.map.json --verify-{target} {path}");
        assert_eq!(
            w.json(&format!("{project} {verify}"))["verified"],
            json!(["map", target])
        );
        w.run(
            &format!("project xumi.toml --config shared {verify}"),
            Some("E_STALE_MAP"),
        );
        w.write(&path, "bad");
        w.run(&format!("{project} {verify}"), Some("E_STALE_RTL"));
        w.write(&path, rtl);
        w.run(&format!("{project} {verify}"), None);
        let export = format!("export xumi.toml --config split --format {target} --out {target}");
        let manifest = w.json(&export);
        assert_eq!(manifest["project"]["identity"], plan["identity"]);
        assert_eq!(manifest["project"]["verification"]["checked"], 7);
        assert_eq!(w.read(&format!("{target}/design.{target}")), w.read(&path));
        assert_eq!(w.read(&format!("{target}/map.json")).as_bytes(), dual);
        assert_eq!(w.json(&format!("{export} --check")), manifest);
        w.run(
            &format!("{export} --check --timing board.xumt"),
            Some("E_EXPORT"),
        );
    }
    for target in ["rtlil", "gates"] {
        w.write(
            target,
            w.run(&format!("{source} --emit {target}"), None).stdout,
        );
    }
    let receipt = w.json(&format!(
        "{project} --verify-map netmap --verify-sv top.sv --verify-v top.v \
         --verify-rtlil rtlil --verify-gates gates"
    ));
    assert_eq!(
        receipt["verified"],
        json!(["map", "gates", "rtlil", "sv", "v"])
    );
}

#[test]
fn budget_only_edit_and_failed_test_cannot_publish_a_mixed_pair() {
    let w = Work::trace("restore");
    let project = "project xumi.toml --config split";
    let pair = format!("{project} --map -o out.sv");
    let verify = format!("{project} --verify-map out.sv.map.json --verify-sv out.sv");
    w.write("out.sv.map.json", "keep");
    w.run(&pair, Some("E_IO"));
    assert!(!w.0.join("out.sv").exists());
    assert_eq!(w.read("out.sv.map.json"), "keep");
    fs::remove_file(w.0.join("out.sv.map.json")).unwrap();
    let report = w.json(&pair);
    w.run(&verify, None);
    let original = w.read("board.xumt");
    w.write("board.xumt", original.replace("1.1ns", "1.2ns"));
    assert_ne!(
        w.json(&format!("{project} --plan"))["identity"],
        report["identity"]
    );
    assert_eq!(
        w.read("out.sv").as_bytes(),
        w.run(&format!("{project} --emit sv"), None).stdout
    );
    w.run(&verify, Some("E_STALE_MAP"));
    w.write("board.xumt", original);
    let leaf = w.read("TraceLane.xum");
    w.write("TraceLane.xum", format!("// moved\n{leaf}"));
    w.run(&verify, Some("E_STALE_MAP"));
    w.write("TraceLane.xum", leaf);
    w.run(&verify, None);

    let shared = w.read("shared.jsonl");
    let split = w.read("split.jsonl");
    w.write("split.jsonl", shared);
    let error = w.run(&format!("{project} --map -o failed.sv"), Some("E_MISMATCH"));
    let result: Value = serde_json::from_slice(&error.stderr).unwrap();
    let event = &result["diagnostic"]["event"];
    assert_eq!(event["index"], 2);
    assert_eq!(event["phase"], "after");
    assert_eq!(event["expected"], 255);
    assert_eq!(event["actual"], 1);
    w.run(
        "export xumi.toml --config split --format v --out failed",
        Some("E_MISMATCH"),
    );
    for file in ["failed", "failed.sv", "failed.sv.map.json"] {
        assert!(!w.0.join(file).exists());
    }
    w.write("split.jsonl", split);
    assert_eq!(w.json(&verify)["identity"], report["identity"]);
}

#[test]
fn project_requests_share_the_selection_but_not_previous_test_results() {
    let w = Work::trace("session");
    let mut proc = w
        .command()
        .arg("--session-v1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = proc.stdin.take().unwrap();
    let mut reader = BufReader::new(proc.stdout.take().unwrap());
    let mut request = |payload: Value| {
        writeln!(input, "{payload}").unwrap();
        let mut text = String::new();
        reader.read_line(&mut text).unwrap();
        serde_json::from_str::<Value>(&text).unwrap()
    };
    let plan = json!({"version":1,"top":"xumi.toml","project":{"config":"split","plan":true}});
    let check = json!({"version":1,"top":"xumi.toml","project":{"config":"split","summary":true}});
    assert_eq!(
        request(plan)["project"],
        w.json("project xumi.toml --config split --plan")
    );
    let summary = w.json("project xumi.toml --config split --summary");
    assert_eq!(request(check.clone())["project"], summary);
    let changed = w.read("split.jsonl");
    w.write("split.jsonl", w.read("shared.jsonl"));
    let fail = request(check.clone());
    assert_eq!(fail["diagnostic"]["event"]["index"], 2);
    assert!(fail.get("project").is_none());
    w.write("split.jsonl", changed);
    let bad = request(json!({"version":1,"top":"xumi.toml","project":{"plan":true},"emit":["sv"]}));
    assert_eq!(bad["diagnostic"]["code"], "E_REQUEST");
    assert_eq!(request(check)["project"], summary);
    drop(input);
    assert_eq!(proc.wait().unwrap().code(), Some(1));
}

#[test]
fn unavailable_tests_ambiguous_outputs_and_missing_locks_fail_closed() {
    let w = Work::new("rom");
    w.write("rom.xum", include_str!("../examples/storage/rom.xum"));
    w.write("data.hex", "0a\na5\nff\n");
    w.write(
        "xumi.toml",
        "version=1\ntop='Rom'\nsource='rom.xum'\nimages={CODE='data.hex'}",
    );
    let project = "project xumi.toml";
    w.run("project xumi.toml --summary", Some("E_TRACE"));
    w.run("project xumi.toml --plan --locked", Some("E_LOCK"));
    w.run("project xumi.toml --map -o xumi.lock", Some("E_OUTPUT"));
    w.run(
        "export xumi.toml --out xumi.lock/part --format sv",
        Some("E_OUTPUT"),
    );
    assert!(!w.0.join("xumi.lock").exists());
    let original = w.json("project xumi.toml --map -o rom.sv");
    assert_eq!(original["status"], "not_run");
    assert_eq!(original["tests"], 0);
    let verify = "project xumi.toml --verify-map rom.sv.map.json";
    w.run(verify, None);
    let plan = w.json("project xumi.toml --plan");
    w.write("data.hex", "0a\n5a\nff\n");
    assert_ne!(
        w.json("project xumi.toml --plan")["identity"],
        plan["identity"]
    );
    w.run(verify, Some("E_STALE_MAP"));
    w.write("data.hex", "0a\na5\nff\n");
    w.run(verify, None);
    for incompatible in [
        "--matrix --summary",
        "--emit map --cache cache",
        "--map --emit netmap -o map",
        "--verify-sv rom.sv",
        "--plan --summary",
        "--inputs --plan",
        "--map -o -",
        "--map --write-lock -o top.sv",
    ] {
        w.run(&format!("{project} {incompatible}"), Some("E_REQUEST"));
    }
}

#[test]
fn library_resolution_tracks_absent_candidates_and_dependency_locks() {
    let w = Work::new("library");
    for dir in ["lib", "other"] {
        fs::create_dir(w.0.join(dir)).unwrap();
    }
    w.write(
        "xumi.toml",
        "version=1\ntop='main'\nsource='main.xum'\nlibrary_roots=['lib','other']\ntests={pass='input.jsonl'}",
    );
    w.write(
        "main.xum",
        "import lab as l\nmodule main(in d:bit,out q:bit){inst u=l.pass(d=d) drive q=u.q}",
    );
    w.write(
        "lib/lab.xum",
        "library lab { export pass from \"pass.xum\" }",
    );
    let source = "module pass(in d:bit,out q:bit){drive q=d}";
    w.write("lib/pass.xum", source);
    w.write("input.jsonl", "{\"inputs\":{\"d\":1},\"expect\":{\"q\":1}}");
    w.run("project xumi.toml --write-lock", None);
    let plan = w.json("project xumi.toml --plan");
    assert_eq!(plan["absent"].as_array().unwrap().len(), 1);
    w.run("project xumi.toml --map -o other/lab.xum", Some("E_OUTPUT"));
    assert!(!w.0.join("other/lab.xum").exists());
    w.write("lib/pass.xum", source.replace("q=d", "q=!d"));
    w.run("project xumi.toml --plan", Some("E_LOCK"));
    w.run("project xumi.toml --map -o x.sv", Some("E_LOCK"));
    assert!(!w.0.join("x.sv").exists());
    w.write("lib/pass.xum", source);
    assert_eq!(
        w.json("project xumi.toml --summary")["identity"],
        plan["identity"]
    );
}

#[test]
fn private_dependency_cannot_escape_through_an_already_locked_package() {
    let w = Work::new("boundaries");
    w.write(
        "xumi.toml",
        "version=1\ntop='root'\nsource='root.xum'\ntests={bit='one.jsonl'}\n\
         [dependencies]\nchild={path='child.toml', version='1.0.0'}",
    );
    w.write(
        "child.toml",
        "version=1\ntop='outer'\nsource='outer.xum'\nlibs=['inner.xum']\n\
         [package]\nname='child'\nversion='1.0.0'",
    );
    w.write("one.jsonl", "{\"inputs\":{\"d\":1},\"expect\":{\"q\":1}}\n");
    w.write("inner.xum", "module inner(in d:bit,out q:bit){drive q=d}");
    w.write(
        "outer.xum",
        "module outer(in d:bit,out q:bit){inst u=inner(d=d) drive q=u.q}",
    );
    let source = "module root(in d:bit,out q:bit){inst u=outer(d=d) drive q=u.q}";
    w.write("root.xum", source);
    w.run("project xumi.toml --write-lock", None);
    let args = "project xumi.toml --summary --map -o top.sv";
    w.write("root.xum", source.replace("outer", "inner"));
    let out = w.run(args, Some("E_VISIBILITY"));
    let error: Value = serde_json::from_slice(&out.stderr).unwrap();
    assert_eq!(error["provider"], "child");
    assert_eq!(error["primary"]["file"], "root.xum");
    assert!(!w.0.join("top.sv").exists());
    w.write("root.xum", source);
    assert_eq!(w.json(args)["checked"], 1);
}
