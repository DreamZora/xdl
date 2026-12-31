//! A package is visible only to requests that supply it. Its permissions and
//! contents are re-read even if every circuit definition can be reused.
use serde_json::{json, Value};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdout, Command, Stdio};

#[path = "fixtures/bank.rs"]
mod bank;

const TOP: &str = r#"import local.logic as U
module Top(in d: bit, out y: bit) {
    inst u = U.Pass(d = d)
    drive y = u.y
}"#;
const LEAF: &str = "module Leaf(in d: bit, out y: bit) { drive y = d }";
const TOOLS: &str = "open('unexpected-tool-run','w').close()";

struct Files(PathBuf);

impl Files {
    fn new(label: &str) -> Self {
        let path =
            std::env::temp_dir().join(format!("xumi extensions {} {label}", std::process::id()));
        fs::create_dir(&path).unwrap();
        let s = Self(path.canonicalize().unwrap());
        for (name, data) in [
            ("Top.xum", TOP),
            ("run.jsonl", r#"{"inputs":{"d":1}}"#),
            (
                "own package/package.toml",
                r#"schema=1
name="local"
version="1.0.0"
[dependencies]
"other"="../dep"
[files]
index="entry.xum"
logic="Pass.xum"
tool="task.py"
[libraries]
logic="index"
[tools]
task="tool"
"#,
            ),
            ("own package/task.py", TOOLS),
            (
                "own package/entry.xum",
                r#"library Logic { export Pass from "Pass.xum" }"#,
            ),
            (
                "own package/Pass.xum",
                r#"import other.logic as D
module Pass(in d: bit, out y: bit) {
    inst item = D.Leaf(d = d)
    drive y = item.y
}"#,
            ),
            (
                "dep/package.toml",
                r#"schema=1
name="other"
version="1.0.0"
[files]
index="entry.xum"
dep="Leaf.xum"
[libraries]
logic="index"
"#,
            ),
            (
                "dep/entry.xum",
                r#"library Inner { export Leaf from "Leaf.xum" }"#,
            ),
            ("dep/Leaf.xum", LEAF),
        ] {
            let path = s.0.join(name);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, data).unwrap();
        }
        s
    }

    fn start(&self) -> Session {
        let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .arg("--session-v1")
            .current_dir(&self.0)
            .env_clear()
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let output = BufReader::new(child.stdout.take().unwrap());
        Session {
            child,
            output,
            failed: false,
        }
    }
}

impl Drop for Files {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

struct Session {
    child: Child,
    output: BufReader<ChildStdout>,
    failed: bool,
}

impl Session {
    fn send(&mut self, req: &Value) -> Value {
        writeln!(self.child.stdin.as_mut().unwrap(), "{req}").unwrap();
        let mut line = String::new();
        self.output.read_line(&mut line).unwrap();
        let reply: Value = serde_json::from_str(&line).unwrap();
        assert_eq!(reply["version"], 1);
        self.failed |= reply["ok"] == false;
        reply
    }

    fn reject(&mut self, req: &Value, code: &str) -> Value {
        let r = self.send(req);
        assert_eq!(r["ok"], false, "{r}");
        assert_eq!(r["diagnostic"]["code"], code, "{r}");
        for name in ["bundle", "trace", "rebuilt", "artifacts"] {
            assert!(r.get(name).is_none(), "{r}");
        }
        r["diagnostic"].clone()
    }

    fn finish(self) {
        let out = self.child.wait_with_output().unwrap();
        assert_eq!(out.status.code(), Some(i32::from(self.failed)), "{out:?}");
        assert!(out.stderr.is_empty(), "{out:?}");
    }
}

fn request() -> Value {
    json!({"version":1,"top":"Top.xum","extensions":["own package"],"sim":"run.jsonl",
        "emit":["extension-lock","source-graph","ir","v","sv"]})
}

#[test]
fn package_mutations_refresh_locks_and_missing_inputs_do_not_poison_the_plan() {
    let files = Files::new("hot");
    let mut live = files.start();
    let first = live.send(&request());
    assert_eq!(first["ok"], true, "{first}");
    assert_eq!(first["trace"][0]["after"]["y"], 1);
    let artifacts = &first["artifacts"];
    let lock = &artifacts["extension-lock"];
    assert_eq!(lock["roots"], json!({"local":"local"}));
    assert_eq!(lock["packages"]["local"]["dependencies"], json!(["other"]));
    assert_eq!(
        artifacts["source-graph"]["bindings"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    let tool = files.0.join("own package/task.py");
    fs::remove_file(&tool).unwrap();
    live.reject(&request(), "E_EXTENSION");
    fs::write(&tool, format!("{TOOLS}\n")).unwrap();
    let second = live.send(&request());
    assert_eq!(second["plan_reused"], true, "{second}");
    assert_eq!(second["rebuilt"], json!([]));
    assert_ne!(second["artifacts"]["extension-lock"], *lock);
    assert_eq!(second["artifacts"]["sv"], artifacts["sv"]);
    fs::write(&tool, TOOLS).unwrap();
    let leaf = files.0.join("dep/Leaf.xum");
    fs::write(&leaf, LEAF.replace("= d", "= !d")).unwrap();
    let changed = live.send(&request());
    assert_eq!(changed["trace"][0]["after"]["y"], 0, "{changed}");
    assert_ne!(changed["artifacts"]["extension-lock"], *lock);
    let mut cold = files.start();
    let check = cold.send(&request());
    assert_eq!(changed["artifacts"], check["artifacts"]);
    assert_eq!(changed["trace"], check["trace"]);
    cold.finish();
    fs::write(leaf, LEAF).unwrap();
    assert_eq!(live.send(&request())["artifacts"], *artifacts);
    assert!(!files.0.join("unexpected-tool-run").exists());
    live.finish();
}

#[test]
fn root_visibility_is_checked_before_streaming_or_reuse() {
    let files = Files::new("switch");
    let mut live = files.start();
    let mut req = request();
    req["stream_trace"] = json!(true);
    let ordinary = live.send(&req);
    let mut missing = req.clone();
    missing.as_object_mut().unwrap().remove("extensions");
    missing["emit"] = json!(["sv"]);
    live.reject(&missing, "E_IMPORT");

    // An unsaved top may use a private dependency only if the current
    // request explicitly publishes that package as well.
    let mut private = req.clone();
    let top = files.0.join("Draft.xum");
    let alternate = TOP
        .replace("local.logic", "other.logic")
        .replace("U.Pass", "U.Leaf");
    private["top"] = json!(top);
    private["overlays"] = json!({top.to_str().unwrap():alternate});
    let error = live.reject(&private, "E_EXTENSION");
    assert_eq!(error["primary"]["file"], json!(top), "{error}");
    assert_eq!(error["primary"]["line"], 1);
    assert_eq!(error["primary"]["column"], 8);
    let mut explicit = private.clone();
    explicit["extensions"] = json!(["own package", "dep"]);
    let allowed = live.send(&explicit);
    assert_eq!(allowed["ok"], true, "{allowed}");
    assert_eq!(allowed["trace"], ordinary["trace"]);
    live.reject(&private, "E_EXTENSION");

    let mut edited = req.clone();
    edited["overlays"] =
        json!({files.0.join("dep/Leaf.xum").to_str().unwrap():LEAF.replace("= d","= !d")});
    live.reject(&edited, "E_CHANGED");
    let restored = live.send(&req);
    assert_eq!(restored["trace"], ordinary["trace"]);
    assert_eq!(restored["artifacts"], ordinary["artifacts"]);
    live.finish();
}

#[test]
fn no_implicit_package_loading_or_partial_capture() {
    let files = Files::new("capture");
    let mut live = files.start();
    let mut req = request();
    req["capture"] = json!(true);
    req["extensions"] = json!(["missing package"]);
    let diagnostic = live.reject(&req, "E_REQUEST");
    assert!(diagnostic["message"].as_str().unwrap().contains("capture"));
    req["capture"] = json!(false);
    live.reject(&req, "E_EXTENSION");
    for invalid in [Value::Null, json!("path"), json!([]), json!([1])] {
        req["extensions"] = invalid;
        live.reject(&req, "E_REQUEST");
    }
    req["extensions"] = json!([]);
    req["emit"] = json!([]);
    req["capture"] = json!(true);
    let ordinary = live.send(&req);
    assert_eq!(ordinary["diagnostic"]["code"], "E_IMPORT");
    assert!(ordinary["bundle"].is_object());
    assert_eq!(live.send(&request())["ok"], true);
    live.finish();
}

#[test]
fn locked_requests_recheck_unused_tools_before_reusing_hardware() {
    let files = Files::new("lock");
    let mut live = files.start();
    let first = live.send(&request());
    let mut locked = request();
    locked["extension_lock"] = json!("closure.json");
    let lock_path = files.0.join("closure.json");
    let error = live.reject(&locked, "E_LOCK");
    assert_eq!(error["primary"]["file"], "closure.json");
    fs::write(&lock_path, first["artifacts"]["extension-lock"].to_string()).unwrap();
    let second = live.send(&locked);
    assert_eq!(second["artifacts"], first["artifacts"]);
    let tool = files.0.join("own package/task.py");
    fs::write(&tool, format!("{TOOLS}\n")).unwrap();
    live.reject(&locked, "E_LOCK");
    fs::write(tool, TOOLS).unwrap();
    let restored = live.send(&locked);
    assert_eq!(restored["artifacts"], first["artifacts"]);
    assert_eq!(restored["plan_reused"], true);
    fs::write(lock_path, "{}").unwrap();
    live.reject(&locked, "E_LOCK");
    locked["extensions"] = json!([]);
    locked["emit"] = json!([]);
    live.reject(&locked, "E_REQUEST");
    for value in [json!(""), json!("-"), json!(42), Value::Null] {
        let mut invalid = request();
        invalid["extension_lock"] = value;
        live.reject(&invalid, "E_REQUEST");
    }
    live.finish();
}

#[test]
fn explicit_top_and_libs_cannot_launder_package_sources() {
    let files = Files::new("explicit");
    let mut live = files.start();
    let mut req = request();
    req["top"] = json!("dep/Leaf.xum");
    live.reject(&req, "E_EXTENSION");
    let mut req = request();
    req["libs"] = json!(["dep/Leaf.xum"]);
    live.reject(&req, "E_EXTENSION");
    #[cfg(unix)]
    {
        let alias = files.0.join("Alias.xum");
        fs::hard_link(files.0.join("dep/Leaf.xum"), &alias).unwrap();
        req["libs"] = json!([alias]);
        live.reject(&req, "E_EXTENSION");
    }
    assert_eq!(live.send(&request())["ok"], true);
    live.finish();
}

#[test]
fn cli_lock_and_stateful_models_replay_in_both_clock_modes() {
    let files = Files::new("edges");
    let sample = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("examples/stage54bind");
    let extension = files.0.join("bank package");
    bank::copy_package(&sample, &extension);
    let issued = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .current_dir(&files.0)
        .env_clear()
        .arg("--extension")
        .arg(&extension)
        .args(["--emit", "extension-lock", "-o", "bank.lock"])
        .output()
        .unwrap();
    assert!(issued.status.success(), "{issued:?}");
    let mut events = String::new();
    let mut steps = String::new();
    for rst in [1, 0] {
        let mut row = json!({"inputs":{"rst":rst,"en_l":1,"en_r":0,"d_l":1,"d_r":1,"a":7,"b":5}});
        steps.push_str(&format!("{row}\n"));
        for clk in [0, 1] {
            row["inputs"]["clk"] = json!(clk);
            events.push_str(&format!("{row}\n"));
        }
    }
    fs::write(files.0.join("events.jsonl"), events).unwrap();
    fs::write(files.0.join("sim.jsonl"), steps).unwrap();
    let mut live = files.start();
    let mut req = json!({"version":1, "top":sample.join("Bank.xum"),
        "extensions":[extension],"extension_lock":"bank.lock","events":"events.jsonl"});
    let first = live.send(&req);
    assert_eq!(first["ok"], true, "{first}");
    let unknown = json!({"q_l":null,"q_r":null,"grant":null,"product":35});
    let reset = json!({"q_l":0,"q_r":0,"grant":0,"product":35});
    let loaded = json!({"q_l":1,"q_r":0,"grant":1,"product":35});
    for (i, expected) in [&unknown, &reset, &reset, &loaded].into_iter().enumerate() {
        assert_eq!(&first["trace"][i]["after"], expected);
    }
    let again = live.send(&req);
    assert_eq!(again["plan_reused"], true);
    assert_eq!(first["trace"], again["trace"]);
    req.as_object_mut().unwrap().remove("events");
    req["sim"] = json!("sim.jsonl");
    let steps = live.send(&req);
    assert_eq!(steps["trace"][0]["after"], reset);
    assert_eq!(steps["trace"][1]["after"], loaded);
    #[cfg(feature = "llvm-orc")]
    {
        req["engine"] = json!("orc");
        let jit = live.send(&req);
        assert_eq!(jit["ok"], true, "{jit}");
        assert_eq!(jit["trace"][2]["engine"], "orc");
        assert_eq!(jit["trace"][0], steps["trace"][0]);
        assert_eq!(jit["trace"][1], steps["trace"][1]);
        assert_eq!(live.send(&req)["plan_reused"], true);
    }
    live.finish();
}
