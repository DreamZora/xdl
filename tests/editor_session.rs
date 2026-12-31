//! Check the exact candidate over stdio. No editor plugin or compiler proxy.
mod editor_client;
use editor_client::Client;
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

fn document(uri: &str, version: i64) -> Value {
    json!({"textDocument":{"uri":uri,"version":version}})
}

fn diagnostics(c: &mut Client, uri: &str, version: Option<i64>) -> Value {
    let packet = c.receive();
    assert_eq!(
        packet["method"], "textDocument/publishDiagnostics",
        "{packet}"
    );
    let params = &packet["params"];
    assert_eq!(params["uri"], uri);
    assert_eq!(params["version"], json!(version));
    params["diagnostics"].clone()
}

fn edit(c: &mut Client, uri: &str, version: i64, changes: Value) {
    let mut params = document(uri, version);
    params["contentChanges"] = changes;
    c.notify("textDocument/didChange", params);
}

fn replace(c: &mut Client, uri: &str, version: i64, text: &str) -> Value {
    edit(c, uri, version, json!([{"text":text}]));
    diagnostics(c, uri, Some(version))
}

fn baseline(c: &mut Client, uri: &str, version: i64) -> Value {
    let response = c.request("xumi/hardwareBaseline", document(uri, version));
    let token = &response["result"]["baseline"];
    assert!(token.is_string(), "{response}");
    token.clone()
}

fn diff(c: &mut Client, uri: &str, version: i64, token: &Value) -> Value {
    let mut params = document(uri, version);
    params["baseline"] = token.clone();
    c.request("xumi/hardwareDiff", params)
}

struct Temp(PathBuf);
impl Temp {
    fn new(name: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xumi-session-{name}-{}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
    fn put(&self, name: &str, text: &str) {
        fs::write(self.0.join(name), text).unwrap()
    }
    fn uri(&self, name: &str) -> String {
        format!("file://{}", self.0.join(name).display())
    }
    fn server(&self) -> Client {
        Client::start(&["--project", self.0.join("xumi.toml").to_str().unwrap()])
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap()
    }
}

#[test]
fn unsaved_leaf_cost_stale_edits_failure_recovery_and_undo() {
    let files = Temp::new("leaf");
    let leaf = "sample_stage.xum";
    let dir = PathBuf::from("experiments/stage124/ports");
    for name in [leaf, "readout.xum", "activity.xum", "xumi.toml"] {
        fs::copy(dir.join(name), files.0.join(name)).unwrap();
    }
    let original = fs::read_to_string(files.0.join(leaf)).unwrap();
    let delayed = original
        .replace(
            "next sample",
            "reg delayed: uint[W] = 0\n        next sample",
        )
        .replace(
            "drive q = sample",
            "next delayed = sample\n        drive q = delayed",
        );
    let uri = files.uri(leaf);
    let mut c = files.server();
    c.open(&uri, &original);
    assert_eq!(diagnostics(&mut c, &uri, Some(1)), json!([]));
    let token = baseline(&mut c, &uri, 1);
    assert_eq!(replace(&mut c, &uri, 2, &delayed), json!([]));
    assert_eq!(diff(&mut c, &uri, 1, &token)["error"]["code"], -32801);
    let report = diff(&mut c, &uri, 2, &token)["result"].clone();
    assert_eq!(report["status"], "ok", "{report}");
    assert_eq!(report["baselineVersions"][&uri], 1);
    assert_eq!(report["versions"][&uri], 2);
    assert_eq!(report["edit"]["reused"], json!(["activity$W$7"]));
    let hardware = &report["diff"];
    assert_eq!(hardware["old"]["metrics"]["register_bits"], 14);
    assert_eq!(hardware["new"]["metrics"]["register_bits"], 28);
    assert_eq!(hardware["new"]["outputs"]["busy"]["latency"], 0);
    assert_eq!(hardware["warnings"][0]["kind"], "latency");
    for (name, pin) in [("a", "left"), ("b", "right")] {
        assert_eq!(hardware["old"]["outputs"][pin]["latency"], 1);
        assert_eq!(hardware["new"]["outputs"][pin]["latency"], 2);
        let state = hardware["changes"]
            .as_array()
            .unwrap()
            .iter()
            .find(|x| x["kind"] == "register" && x["path"] == format!("readout.{name}.delayed"))
            .unwrap();
        let location = &state["new"]["location"];
        assert_eq!(location["uri"], uri);
        assert_eq!(location["range"]["start"], json!({"line":3,"character":12}));
    }
    assert_eq!(diff(&mut c, &uri, 2, &token)["result"], report);
    let invalid = replace(&mut c, &uri, 3, &delayed.replace("= din", "= ghost"));
    assert_eq!(invalid[0]["code"], "E_NAME");
    assert_eq!(
        invalid[0]["data"],
        json!({"instance":"readout.a","params":{"W":7}})
    );
    assert_eq!(
        invalid[0]["relatedInformation"][0]["location"]["uri"],
        files.uri("readout.xum")
    );
    let bad = diff(&mut c, &uri, 3, &token);
    assert_eq!(bad["result"]["status"], "invalid");
    assert!(bad["result"].get("diff").is_none());
    assert_eq!(bad["result"]["diagnostics"][0]["diagnostic"], invalid[0]);
    assert_eq!(replace(&mut c, &uri, 4, &delayed), json!([]));
    assert_eq!(&diff(&mut c, &uri, 4, &token)["result"]["diff"], hardware);
    assert_eq!(replace(&mut c, &uri, 5, &original), json!([]));
    assert_eq!(
        diff(&mut c, &uri, 5, &token)["result"]["diff"]["changed"],
        false
    );
    let second = baseline(&mut c, &uri, 5);
    assert_eq!(diff(&mut c, &uri, 5, &token)["error"]["code"], -32801);
    for path in [leaf, "activity.xum", "xumi.toml", "xumi.lock"] {
        let p = files.0.join(path);
        let bytes = fs::read(&p).ok();
        files.put(path, "\n");
        assert_eq!(diff(&mut c, &uri, 5, &second)["error"]["code"], -32801);
        if let Some(data) = bytes {
            fs::write(p, data).unwrap()
        } else {
            fs::remove_file(p).unwrap()
        }
    }
    c.notify("textDocument/didClose", document(&uri, 5));
    assert_eq!(diagnostics(&mut c, &uri, None), json!([]));
    c.open(&uri, &original);
    assert_eq!(diagnostics(&mut c, &uri, Some(1)), json!([]));
    assert_eq!(diff(&mut c, &uri, 1, &second)["error"]["code"], -32801);
    c.shutdown();
    assert_eq!(fs::read_to_string(files.0.join(leaf)).unwrap(), original);
}

fn span(line: usize, start: usize, end: usize) -> Value {
    json!({"start":{"line":line,"character":start},"end":{"line":line,"character":end}})
}

#[test]
fn utf16_partial_changes_range_format_and_frame_recovery() {
    let mut c = Client::start(&[]);
    c.raw(b"{");
    assert_eq!(c.receive()["error"]["code"], -32700);
    c.raw(b"[]");
    assert_eq!(c.receive()["error"]["code"], -32600);
    assert_eq!(c.request("unknown", Value::Null)["error"]["code"], -32601);
    for bad in [
        "file:///tmp/%ff.xum",
        "file://remote/reject.xum",
        "file:///tmp/%00.xum",
        "https://a.xum",
    ] {
        c.open(bad, "");
        assert_eq!(c.receive()["method"], "window/logMessage");
    }
    let dir = Temp::new("utf16");
    let uri = &dir.uri("%E8%AF%BB%20%23%25.xum");
    c.open(
        uri,
        "module M(in x:bit,out y:bit){\r\n// 😀abc\r\ndrive y=😀\r\n}",
    );
    let issue = diagnostics(&mut c, uri, Some(1));
    assert_eq!(issue[0]["code"], "E_SYNTAX");
    assert_eq!(issue[0]["range"], span(2, 8, 10));
    edit(
        &mut c,
        uri,
        2,
        json!([
            {"range":span(1,5,8),"text":"new"},
            {"range":span(2,8,10),"rangeLength":2,"text":"x"}
        ]),
    );
    assert_eq!(diagnostics(&mut c, uri, Some(2)), json!([]));
    let token = baseline(&mut c, uri, 2);
    edit(&mut c, uri, 2, json!([{"text":"stale"}]));
    assert_eq!(c.receive()["method"], "window/logMessage");
    edit(
        &mut c,
        uri,
        3,
        json!([
            {"range":span(1,5,8),"text":"should be discarded"},
            {"range":span(1,4,5),"text":"split surrogate"}
        ]),
    );
    assert_eq!(c.receive()["method"], "window/logMessage");
    let mut request = document(uri, 2);
    request["options"] = json!({"tabSize":2,"insertSpaces":true});
    request["range"] = json!({"start":{"line":1,"character":3},"end":{"line":3,"character":0}});
    let choice = c.request("textDocument/rangeFormatting", request.clone());
    assert_eq!(
        choice["result"][0]["newText"],
        "  // 😀new\r\n  drive y = x"
    );
    assert_eq!(
        choice["result"][0]["range"]["end"],
        json!({"line":2,"character":9})
    );
    let edit = c.request("textDocument/formatting", request.clone());
    let nice = "module M(in x: bit, out y: bit) {\r\n  // 😀new\r\n  drive y = x\r\n}";
    assert_eq!(edit["result"][0]["newText"], nice);
    assert_eq!(replace(&mut c, uri, 3, nice), json!([]));
    assert_eq!(
        diff(&mut c, uri, 3, &token)["result"]["diff"]["changed"],
        false
    );
    assert_eq!(
        c.request("textDocument/formatting", request.clone())["error"]["code"],
        -32801
    );
    request["textDocument"]["version"] = json!(3);
    assert_eq!(
        c.request("textDocument/formatting", request)["result"],
        json!([])
    );
    c.shutdown();
    assert_eq!(fs::read_dir(&dir.0).unwrap().count(), 0);
}

#[test]
fn invalid_frame_boundary_is_fatal() {
    for header in [
        "Content-Length: -1",
        "Content-Length: 1\r\nContent-Length: 1",
        "Content-Length: 20000000",
        "Content-Length: 2",
    ] {
        let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .args(["editor", "lsp"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        write!(child.stdin.take().unwrap(), "{header}\r\n\r\n!").unwrap();
        let output = child.wait_with_output().unwrap();
        assert_eq!(output.status.code(), Some(2));
        assert!(output.stdout.is_empty());
    }
}

#[test]
fn project_keeps_imports_and_timing_in_their_original_files() {
    let root = fs::canonicalize("experiments/logical_project/workspace").unwrap();
    let mut c = Client::start(&["--project", root.join("xumi.toml").to_str().unwrap()]);
    for (file, old, new, kind, paths) in [
        (
            "normal/Add.xum",
            "a +& b",
            "a +& a",
            "driver",
            vec![
                "PipeAdd.carry.op.add.cell.wide",
                "PipeAdd.narrow.op.add.cell.wide",
            ],
        ),
        (
            "io.xumt",
            "10ns",
            "8ns",
            "clock_constraint",
            vec!["PipeAdd.clk"],
        ),
    ] {
        let path = root.join(file);
        let text = fs::read_to_string(&path).unwrap();
        let uri = &format!("file://{}", path.display());
        c.open(uri, &text);
        assert_eq!(diagnostics(&mut c, uri, Some(1)), json!([]));
        let pin = baseline(&mut c, uri, 1);
        assert_eq!(replace(&mut c, uri, 2, &text.replace(old, new)), json!([]));
        let report = diff(&mut c, uri, 2, &pin);
        let changes = report["result"]["diff"]["changes"].as_array().unwrap();
        assert_eq!(changes.len(), paths.len());
        for change in changes {
            assert_eq!(change["kind"], kind);
            assert!(paths.contains(&change["path"].as_str().unwrap()));
            assert_eq!(change["new"]["location"]["uri"], *uri);
        }
        c.notify("textDocument/didClose", document(uri, 2));
        assert_eq!(diagnostics(&mut c, uri, None), json!([]));
    }
    c.shutdown();
}

#[test]
fn scoped_library_roots_and_live_memory_images() {
    let files = Temp::new("rom");
    files.put(
        "xumi.toml",
        r#"version=1
top="play"
source="play.xum"
library_roots=["lib","extras"]
[images]
CODE="body.hex"
"#,
    );
    files.put(
        "play.xum",
        "import util.bits as B
module play(in clk: clock, in rst: bit, in addr: uint[2], out q: bit) {
    sync rising(clk) reset high(rst) {
        rom table: uint[8] depth 3 init CODE
        port value = read_now(table, addr)
        inst reader = B.pick(word = value)
        drive q = reader.q
    }
}
",
    );
    for base in ["lib/util", "extras/util"] {
        fs::create_dir_all(files.0.join(base)).unwrap()
    }
    let library = "library bits { export pick from \"pick.xum\" }";
    files.put("lib/util/bits.xum", library);
    let leaf = "lib/util/pick.xum";
    let code = "module pick(in word:uint[8],out q:bit){drive q=bit_at(word,0)}";
    files.put(leaf, code);
    let words = "00\n01\n02\n";
    files.put("body.hex", words);
    let mut c = files.server();
    let uri = &files.uri(leaf);
    let image = &files.uri("body.hex");
    c.open(uri, code);
    assert_eq!(diagnostics(&mut c, uri, Some(1)), json!([]));
    let token = baseline(&mut c, uri, 1);
    assert_eq!(
        replace(&mut c, uri, 2, &code.replace(",0", ",1")),
        json!([])
    );
    let result = diff(&mut c, uri, 2, &token);
    let report = &result["result"]["diff"];
    assert_eq!(report["new"]["metrics"]["rom_bits"], 24);
    assert!(report["changes"]
        .as_array()
        .unwrap()
        .iter()
        .any(|change| change["path"] == "play.reader.q"));
    files.put("extras/util/bits.xum", library);
    assert_eq!(diff(&mut c, uri, 2, &token)["error"]["code"], -32801);
    fs::remove_file(files.0.join("extras/util/bits.xum")).unwrap();
    c.open(image, "00\nZZ\n02\n");
    let issues = diagnostics(&mut c, image, Some(1));
    assert_eq!(issues[0]["code"], "E_IMAGE");
    assert_eq!(issues[0]["range"]["start"]["line"], 1);
    assert_eq!(diagnostics(&mut c, uri, Some(2)), json!([]));
    assert_eq!(
        diff(&mut c, image, 1, &token)["result"]["status"],
        "invalid"
    );
    assert_eq!(
        c.request("textDocument/formatting", document(image, 1))["result"],
        json!([])
    );
    assert_eq!(replace(&mut c, image, 2, words), json!([]));
    assert_eq!(diagnostics(&mut c, uri, Some(2)), json!([]));
    assert_eq!(diff(&mut c, image, 2, &token)["result"]["status"], "ok");
    files.put("body.hex", "00\n02\n03\n");
    assert_eq!(diff(&mut c, image, 2, &token)["error"]["code"], -32801);
    c.shutdown();
}

#[test]
fn stale_rename_preparations_and_repaired_closed_dependencies() {
    let files = Temp::new("rename");
    let top = "module top(out q:uint[4]) { const N=3 inst u=child(d=N) drive q=u.q }";
    let leaf = "module child(in d:uint[4],out q:uint[4]) { drive q=d }";
    files.put(
        "xumi.toml",
        "version=1\ntop=\"top\"\nsource=\"top.xum\"\nlibs=[\"child.xum\"]\n",
    );
    files.put("top.xum", top);
    files.put("child.xum", leaf);
    let mut c = files.server();
    let uri = &files.uri("top.xum");
    c.open(uri, top);
    assert_eq!(diagnostics(&mut c, uri, Some(1)), json!([]));
    let site = json!({"textDocument":{"uri":uri},"position":{"line":0,"character":top.find("N=").unwrap()}});
    let mut rename = site.clone();
    rename["newName"] = json!("Count");
    for test in 0..2 {
        assert_eq!(
            c.request("textDocument/prepareRename", site.clone())["result"]["placeholder"],
            "N"
        );
        if test == 0 {
            assert_eq!(replace(&mut c, uri, 2, top), json!([]))
        } else {
            files.put("child.xum", &leaf.replace("q=d", "q=missing"));
        }
        assert_eq!(
            c.request("textDocument/rename", rename.clone())["error"]["code"],
            -32801
        );
    }
    edit(&mut c, uri, 3, json!([{"text":top}]));
    assert_eq!(
        diagnostics(&mut c, &files.uri("child.xum"), None)[0]["code"],
        "E_NAME"
    );
    assert_eq!(diagnostics(&mut c, uri, Some(3)), json!([]));
    files.put("child.xum", leaf);
    let pin = baseline(&mut c, uri, 3);
    let answer = diff(&mut c, uri, 3, &pin);
    assert_eq!(answer["result"]["diagnostics"], json!([]));
    assert_eq!(answer["result"]["diff"]["changed"], false);
    c.shutdown();
}
