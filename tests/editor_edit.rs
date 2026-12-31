//! The editor never writes sources. The test client adopts one preview at a
//! time only in a private workspace and checks inverses against its own bytes.
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Output, Stdio};

struct Case(PathBuf);

impl Case {
    fn new(case: &str, top: &str, libs: &[(&str, &str)]) -> Self {
        let root = std::env::temp_dir().join(format!("xumi-edit-{case}-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::write(root.join("top.xum"), top).unwrap();
        let mut names = vec![];
        for (name, contents) in libs {
            fs::write(root.join(name), contents).unwrap();
            names.push(*name);
        }
        fs::write(
            root.join("xumi.toml"),
            format!("version = 1\nsource = \"top.xum\"\ntop = \"top\"\nlibs = {names:?}\n"),
        )
        .unwrap();
        Self(root)
    }

    fn file(&self, name: &str) -> String {
        self.0.join(name).into_os_string().into_string().unwrap()
    }

    fn run(&self, plan: Option<Value>) -> Output {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0)
            .args(["editor", "edit", "--project", "xumi.toml"])
            .env_clear()
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if let Some(plan) = plan {
            let mut child = cmd.arg("-").stdin(Stdio::piped()).spawn().unwrap();
            child
                .stdin
                .take()
                .unwrap()
                .write_all(plan.to_string().as_bytes())
                .unwrap();
            child.wait_with_output().unwrap()
        } else {
            cmd.output().unwrap()
        }
    }

    fn ok(&self, plan: Option<Value>) -> Value {
        let out = self.run(plan);
        assert!(out.status.success(), "{out:?}");
        serde_json::from_slice(&out.stdout).unwrap()
    }

    fn pin(&self) -> Value {
        self.ok(None)["snapshot"].take()
    }

    fn reject(&self, plan: Value, error: &str) {
        let out = self.run(Some(plan));
        assert_eq!(out.status.code(), Some(2), "{out:?}");
        assert!(out.stdout.is_empty());
        assert!(
            String::from_utf8_lossy(&out.stderr).contains(error),
            "expected {error:?}, got {}",
            String::from_utf8_lossy(&out.stderr)
        );
    }
}

impl Drop for Case {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

const TOP: &str = "module top(in a:bit,in b:bit,out x:bit,out y:bit){\r\n\
    inst left=cell(d=a) // 🟠\r\n\
    inst right=cell[N=1](d=b,) drive x=left.q drive y=right.q\r\n}";
const CELL: &str =
    "module cell[N:pos=1,M:pos=1](in d:bit,out q:bit){\r\n    drive q=(d // 🟢\r\n    )\r\n}";

fn shared() -> Value {
    json!({
        "edits":[{"op":"add_input","module":"cell","name":"gate","type":"bit",
                  "bindings":{"top.left":"b","top.right":"a"}},
                 {"op":"drive","module":"cell","name":"q","let":"gated","value":"gate & d"}],
        "wiring":{"top":"top","checks":{"top.left.gate":["input",1,"b"],"top.right.gate":["input",1,"a"]}}
    })
}

#[test]
fn complete_shared_plan_and_undo_preserve_comments_and_line_endings() {
    let case = Case::new("shared", TOP, &[("cell.xum", CELL)]);
    let mut plan = shared();
    plan["baseline"] = case.pin();
    let result = case.ok(Some(plan.clone()));
    assert_eq!(result["wiring"]["checked"], 2);
    let top = case.file("top.xum");
    let leaf = case.file("cell.xum");
    let files = result["overlays"].as_object().unwrap();
    assert_eq!(files.len(), 2);
    assert_eq!(fs::read_to_string(&top).unwrap(), TOP);
    assert_eq!(fs::read_to_string(&leaf).unwrap(), CELL);
    assert!(files[&leaf]
        .as_str()
        .unwrap()
        .contains("let gated = gate & d\r\n    drive q=gated // 🟢"));
    assert!(files[&top]
        .as_str()
        .unwrap()
        .contains("(d=a, gate = b) // 🟠"));
    assert!(files[&top].as_str().unwrap().contains("(d=b, gate = a)"));
    let undo = result["undo"].clone();
    case.reject(undo.clone(), "E_STALE");
    for (path, body) in files {
        let text = body.as_str().unwrap();
        assert!(!text.replace("\r\n", "").contains('\n'));
        fs::write(path, text).unwrap();
    }
    case.reject(plan, "E_STALE");
    let mut bad = undo.clone();
    bad["restore"]["overlays"][&top] = json!(format!("{TOP}\r\n"));
    case.reject(bad, "E_STALE");
    let restored = case.ok(Some(undo));
    assert_eq!(restored["overlays"][&top], TOP);
    assert_eq!(restored["overlays"][&leaf], CELL);
    assert_eq!(restored["snapshot"], result["baseline"]);
}

#[test]
fn instance_changes_target_one_site_and_preserve_other_formals() {
    let case = Case::new("local", TOP, &[("cell.xum", CELL)]);
    let base = case.pin();
    let out = case.ok(Some(json!({"baseline":base,"edits":[
        {"op":"parameter","instance":"top.left","name":"N","value":"2"},
        {"op":"parameter","instance":"top.left","name":"M","value":"3"},
        {"op":"default","module":"cell","name":"M","value":"4"},
        {"op":"bind","instance":"top.right","name":"d","value":"a"}
    ],"wiring":{"top":"top","checks":{"top.right.d":["input",1,"a"]}}})));
    assert_eq!(
        out["overlays"][case.file("top.xum")],
        TOP.replace("cell(d=a)", "cell[N = 2, M = 3](d=a)")
            .replace("d=b", "d=a")
    );
    assert_eq!(
        out["overlays"][case.file("cell.xum")],
        CELL.replace("M:pos=1", "M:pos=4")
    );
    assert!(out["diff"]["changes"]
        .as_array()
        .unwrap()
        .iter()
        .any(|change| change["path"] == "top.right.d"));
}

#[test]
fn partial_invalid_or_stale_input_never_leaks_an_overlay() {
    let case = Case::new("invalid", TOP, &[("cell.xum", CELL)]);
    let mut good = shared();
    good["baseline"] = case.pin();
    let mut bad = good.clone();
    bad["edits"][0]["bindings"]["top.right"] = json!("b");
    case.reject(bad, "E_WIRING");
    let mut bad = good.clone();
    bad["edits"][0]["bindings"]
        .as_object_mut()
        .unwrap()
        .remove("top.right");
    case.reject(bad, "missing top.right.gate");
    let mut bad = good.clone();
    bad["wiring"]["checks"]
        .as_object_mut()
        .unwrap()
        .remove("top.right.gate");
    case.reject(bad, "missing rule for top.right.gate");
    let mut bad = good.clone();
    bad["edits"]
        .as_array_mut()
        .unwrap()
        .push(good["edits"][1].clone());
    case.reject(bad, "E_DUP");
    for (key, v, code) in [
        ("let", "d", "E_DUP"),
        ("let", "reg", "E_NAME"),
        ("value", "unknown & d", "E_NAME"),
        ("value", "d drive q=d", "exactly one expression"),
    ] {
        let mut bad = good.clone();
        bad["edits"][1][key] = json!(v);
        case.reject(bad, code);
    }
    fs::write(case.file("top.xum"), TOP.replace('🟠', "🟡")).unwrap();
    case.reject(good.clone(), "E_STALE");
    fs::write(case.file("top.xum"), TOP).unwrap();
    case.ok(Some(good));
    assert_eq!(fs::read_to_string(case.file("cell.xum")).unwrap(), CELL);
}

#[cfg(feature = "static-generate")]
#[test]
fn unexpanded_and_repeated_calls_are_not_unique_sites() {
    let text = TOP.replace("drive x=", "if 0 == 1 { inst hidden=cell(d=a) } drive x=");
    let case = Case::new("unused", &text, &[("cell.xum", CELL)]);
    let mut plan = shared();
    plan["baseline"] = case.pin();
    case.reject(plan, "unchecked potential reference");

    let outer = TOP
        .replace("cell(d=a)", "wrap(d=a)")
        .replace("cell[N=1](d=b,)", "wrap(d=b)");
    let wrapper = "module wrap(in d:bit,out q:bit){inst inner=cell(d=d) drive q=inner.q}";
    let case = Case::new(
        "nested",
        &outer,
        &[("cell.xum", CELL), ("wrap.xum", wrapper)],
    );
    case.reject(
        json!({"baseline":case.pin(),"edits":[
            {"op":"parameter","instance":"top.left.inner","name":"N","value":"2"}
        ]}),
        "shares its source call",
    );
}

#[test]
fn imported_modules_are_not_owned_by_the_caller() {
    let top="import Lib from \"lib.xum\"\nmodule top(in d:bit,out q:bit){inst c=Lib.cell(d=d) drive q=c.q}";
    let case = Case::new("lib", top, &[]);
    fs::write(
        case.file("lib.xum"),
        "library Lib { export cell from \"cell.xum\" }",
    )
    .unwrap();
    fs::write(case.file("cell.xum"), CELL).unwrap();
    case.reject(
        json!({"baseline":case.pin(),"edits":[
            {"op":"drive","module":"cell","name":"q","value":"!d"}
        ]}),
        "E_VISIBILITY",
    );
}

#[cfg(feature = "static-generate")]
#[test]
fn changing_configuration_cannot_redirect_a_second_edit() {
    let outer = "module top(in d:bit,out q:bit){inst a=wrap(d=d) drive q=a.q}";
    let wrapper = "module wrap[N:pos=1](in d:bit,out q:bit){
        if N == 1 { inst inner=cell(d=d) } else { inst inner=cell(d=!d) }
        drive q=inner.q
    }";
    let case = Case::new(
        "redirect",
        outer,
        &[("cell.xum", CELL), ("wrap.xum", wrapper)],
    );
    case.reject(
        json!({"baseline":case.pin(),"edits":[
            {"op":"parameter","instance":"top.a","name":"N","value":"2"},
            {"op":"parameter","instance":"top.a.inner","name":"N","value":"3"}
        ]}),
        "redirected",
    );
}

mod editor_client;

#[test]
fn pinned_lsp_edits_check_all_buffer_versions_and_reverse_together() {
    let case = Case::new("lsp", TOP, &[("cell.xum", CELL)]);
    let mut client = editor_client::Client::start(&["--project", &case.file("xumi.toml")]);
    let top = format!("file://{}", case.file("top.xum"));
    let leaf = format!("file://{}", case.file("cell.xum"));
    let buffer = format!("// unsaved\r\n{CELL}");
    client.open(&top, TOP);
    client.receive();
    client.open(&leaf, &buffer);
    for _ in 0..2 {
        assert_eq!(client.receive()["params"]["diagnostics"], json!([]));
    }
    let doc = |version| json!({"textDocument":{"uri":top,"version":version}});
    let base = client.request("xumi/hardwareBaseline", doc(1))["result"]["baseline"].clone();
    let edit = |version, base: &Value, plan: Value| {
        let mut params = doc(version);
        params["baseline"] = base.clone();
        params["plan"] = plan;
        params
    };
    let changes = client.request("xumi/hardwareEdit", edit(1, &base, shared()));
    assert_eq!(changes["result"]["wiring"]["checked"], 2, "{changes}");
    let changes = &changes["result"];
    let docs = changes["documentChanges"].as_array().unwrap();
    assert_eq!(docs.len(), 2);
    // An ordinary client should apply both in one transaction. Even while
    // two change notifications are being sent, no stale pin can be reused.
    for d in docs {
        let mut change = d["textDocument"].clone();
        assert_eq!(change["version"], 1);
        change["version"] = json!(2);
        let replacement = &d["edits"][0];
        client.notify("textDocument/didChange",json!({
            "textDocument":change, "contentChanges":[{"range":replacement["range"],"text":replacement["newText"]}]
        }));
        for _ in 0..2 {
            assert_eq!(
                client.receive()["method"],
                "textDocument/publishDiagnostics"
            );
        }
        // First notification changes only the leaf, not the selected top.
        let version = if change["uri"] == leaf { 1 } else { 2 };
        let stale = client.request("xumi/hardwareEdit", edit(version, &base, shared()));
        assert_eq!(stale["error"]["code"], -32801, "{stale}");
    }
    let active = client.request("xumi/hardwareBaseline", doc(2))["result"]["baseline"].clone();
    let undo = client.request(
        "xumi/hardwareEdit",
        edit(2, &active, changes["undo"].clone()),
    );
    assert_eq!(undo["result"]["snapshot"], changes["baseline"], "{undo}");
    for item in undo["result"]["documentChanges"].as_array().unwrap() {
        assert_eq!(item["textDocument"]["version"], 2);
        let want = if item["textDocument"]["uri"] == leaf {
            buffer.as_str()
        } else {
            TOP
        };
        assert_eq!(item["edits"][0]["newText"], want);
    }
    assert_eq!(fs::read_to_string(case.file("cell.xum")).unwrap(), CELL);
    client.shutdown();
}

#[test]
fn replace_a_formal_type_and_all_caller_bindings_in_one_plan() {
    let top =
        "module top(in a:bit,in b:bit,in first:uint[3],in second:uint[3],out x:bit,out y:bit){
        inst left=cell(d=a) inst right=cell(d=b) drive x=left.q drive y=right.q
    }";
    let cell = "module cell(in d:bit,out q:bit){drive q=d}";
    let case = Case::new("replace", top, &[("cell.xum", cell)]);
    let plan = json!({"baseline":case.pin(),"edits":[
        {"op":"replace_input","module":"cell","name":"d","type":"uint[3]",
         "bindings":{"top.left":"first","top.right":"second"}},
        {"op":"drive","module":"cell","name":"q","value":"d != 0"}
    ],"wiring":{"top":"top","checks":{"top.left.d":["input",3,"first"],"top.right.d":["input",3,"second"]}}});
    let bad = |field: &str, value: &str| {
        let mut bad = plan.clone();
        bad["edits"][0]["bindings"][field] = json!(value);
        bad
    };
    case.reject(bad("top.left", "second"), "E_WIRING");
    case.reject(bad("top.right", "a"), "E_TYPE");
    let ok = case.ok(Some(plan));
    assert_eq!(
        ok["overlays"][case.file("top.xum")],
        top.replace("d=a", "d=first").replace("d=b", "d=second")
    );
    assert_eq!(
        ok["overlays"][case.file("cell.xum")],
        "module cell(in d:uint[3],out q:bit){drive q=d != 0}"
    );
}
