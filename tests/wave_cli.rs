//! Regressions for native capture: verify values on the actual VCD time
//! axis, never by comparing two products of the same writer.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Fixture(PathBuf);
impl Fixture {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi-wave-{name}-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn put(&self, name: &str, text: &str) {
        fs::write(self.0.join(name), text).unwrap();
    }
    fn get(&self, name: &str) -> String {
        fs::read_to_string(self.0.join(name)).unwrap()
    }
    fn run(&self, args: &[&str], code: i32) -> Output {
        let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .arg("wave")
            .args(args)
            .env_clear()
            .current_dir(&self.0)
            .output()
            .unwrap();
        assert_eq!(
            result.status.code(),
            Some(code),
            "{args:?}: {} {}",
            String::from_utf8_lossy(&result.stderr),
            String::from_utf8_lossy(&result.stdout)
        );
        result
    }
    fn report(&self, args: &[&str], code: i32) -> Value {
        let output = self.run(args, code);
        assert!(output.stderr.is_empty(), "{output:?}");
        serde_json::from_slice(&output.stdout).unwrap()
    }
    fn reject(&self, args: &[&str], reason: &str) {
        let output = self.run(args, 1);
        assert!(
            output.stdout.is_empty() && String::from_utf8_lossy(&output.stderr).contains(reason),
            "{output:?}"
        );
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[cfg(all(feature = "named-data", feature = "static-generate"))]
#[test]
fn nested_array_field_and_relative_slice_use_source_layout() {
    let f = Fixture::new("nested");
    f.put(
        "pick.xum",
        "module pick(in d:Row,out q:Row) {
        struct Item { tag:uint[3], data:uint[6] }
        array Row[2]:Item
        drive q=d
    }",
    );
    let data = (5 * 64 + 45) * 512;
    let first = json!({"inputs":{"d":0}});
    let second = json!({"inputs":{"d":data},"expect":{"q":data}});
    f.put("rows.jsonl", &format!("{first}\n{second}\n"));
    let args = [
        "pick.xum",
        "--sim",
        "rows.jsonl",
        "--from",
        "2",
        "--out",
        "pick.vcd",
    ];
    for path in [
        "pick.q[2].tag",
        "pick.q[1].extra",
        "pick.q[1].data[6:1]",
        "other.q",
    ] {
        f.reject(&[&args[..], &["--probe", path]].concat(), "E_PROBE");
        assert!(!f.0.join("pick.vcd").exists());
    }
    let args = [
        &args[..],
        &["--probe", "pick.q[1].data[4:1]", "--probe", "pick.q[1].tag"],
    ]
    .concat();
    let r = f.report(&args, 0);
    assert_eq!(r["status"], "observed");
    assert_eq!(r["checked"], 1);
    assert_eq!(r["wave"]["window"]["phases"], 1);
    let v = f.get("pick.vcd");
    assert!(v.ends_with("#3\nb0110 v0\nb101 v1\n"), "{v}");
    let i: Value = serde_json::from_str(&f.get("pick.vcd.json")).unwrap();
    assert_eq!(i["signals"][0]["lsb"], 10);
    assert_eq!(i["signals"][0]["msb"], 13);
    assert_eq!(i["signals"][1]["lsb"], 15);
    assert_eq!(i["signals"][0]["source"]["file"], "pick.xum");
    assert_eq!(i["axis"]["before_from"], Value::Null);
    f.report(&[&args[..], &["--check"]].concat(), 0);
}

#[test]
fn first_bad_before_ends_the_window_and_precedes_later_malformed_input() {
    let f = Fixture::new("first");
    f.put(
        "top.xum",
        "module top(in clk:clock,in rst:bit,out q:uint[3]){
        sync rising(clk) reset high(rst){ reg count:uint[3]=0 next count=count +% 1 drive q=count }
    }",
    );
    let rows = "{\"inputs\":{\"rst\":1},\"expect\":{\"q\":0}}\n{\"inputs\":{\"rst\":0},\"expect\":{\"q\":1}}\n{\"inputs\":{\"rst\":0},\"before\":{\"q\":0},\"expect\":{\"q\":2}}\n";
    f.put("rows.jsonl", &format!("{rows}bad"));
    let args = [
        "top.xum",
        "--sim",
        "rows.jsonl",
        "--out",
        "err.vcd",
        "--on-failure",
        "--history",
        "1",
    ];
    f.reject(&[&args[..], &["--probe", "top.clk"]].concat(), "E_PROBE");
    let r = f.report(&args, 1);
    let event = &r["diagnostic"]["event"];
    assert_eq!(event["phase"], "before");
    assert_eq!(event["index"], 3);
    assert_eq!(event["expected"], 0);
    assert_eq!(event["actual"], 1);
    assert_eq!(r["wave"]["window"]["last_tick"], 4);
    let v = f.get("err.vcd");
    assert_eq!(
        v.lines().filter(|l| l.starts_with('#')).collect::<Vec<_>>(),
        ["#2", "#3", "#4"]
    );
    assert!(v.contains("b001 v1"));
    assert!(!v.contains("$timescale"));
    let verify = [&args[..], &["--check"]].concat();
    assert_eq!(f.report(&verify, 1)["verified"], true);
    f.put("err.vcd", &v.replace("b001 v1", "b000 v1"));
    f.reject(&verify, "E_STALE");
    f.put("err.vcd", &v);
    f.put(
        "rows.jsonl",
        &rows.replace("\"before\":{\"q\":0}", "\"before\":{\"q\":1}"),
    );
    f.reject(&verify, "E_STALE");
    let r = f.report(
        &[
            "top.xum",
            "--sim",
            "rows.jsonl",
            "--out",
            "ok.vcd",
            "--on-failure",
        ],
        0,
    );
    assert_eq!(r["status"], "passed");
    assert_eq!(r["wave"], Value::Null);
    assert!(!f.0.join("ok.vcd").exists());
    assert!(!f.0.join("ok.vcd.json").exists());
}

#[test]
fn changing_closed_latch_input_cannot_change_held_output() {
    let f = Fixture::new("latch");
    f.put("level.xum", include_str!("../examples/clocks/high.xum"));
    let mut rows = String::new();
    for (gate, d, q) in [
        (0, 0, None),
        (1, 1, Some(1)),
        (0, 0, Some(1)),
        (1, 0, Some(0)),
    ] {
        rows.push_str(&json!({"inputs":{"gate":gate,"d":d},"expect":{"q":q}}).to_string());
        rows.push('\n');
    }
    f.put("rows.jsonl", &rows);
    let args = [
        "level.xum",
        "--events",
        "rows.jsonl",
        "--probe",
        "Transparent.q",
        "--out",
        "q.vcd",
    ];
    f.put("q.vcd.json", "busy");
    f.reject(&args, "E_IO");
    assert!(!f.0.join("q.vcd").exists());
    assert_eq!(f.get("q.vcd.json"), "busy");
    fs::remove_file(f.0.join("q.vcd.json")).unwrap();
    assert_eq!(f.report(&args, 0)["status"], "passed");
    let v = f.get("q.vcd");
    assert!(
        v.ends_with("#0\nxv0\n#1\n#2\n1v0\n#3\n#4\n#5\n#6\n0v0\n#7\n"),
        "{v}"
    );
    f.reject(&args, "E_IO");
    assert_eq!(f.get("q.vcd"), v);
}

#[test]
fn project_configuration_and_unobserved_edits_are_bound_to_the_index() {
    let f = Fixture::new("project");
    f.put("leaf.xum", "module gate(in a:bit,out q:bit){ drive q=a }");
    f.put(
        "top.xum",
        "module top(in a:bit,out q:bit){ inst u=gate(a=a) drive q=u.q }",
    );
    f.put("xumi.toml","version = 1\ntop='top'\nsource='top.xum'\nlibs=['leaf.xum']\ntests={case1='rows.jsonl'}\n[[config]]\nname='first'\n[[config]]\nname='second'\n");
    let rows="{\"inputs\":{\"a\":1},\"expect\":{\"q\":1}}\n{\"inputs\":{\"a\":0},\"expect\":{\"q\":0}}\n";
    f.put("rows.jsonl", rows);
    let args = [
        "xumi.toml",
        "--config",
        "first",
        "--sim",
        "rows.jsonl",
        "--probe",
        "top.u.q",
        "--to",
        "1",
        "--out",
        "first.vcd",
    ];
    f.report(&args, 0);
    let index: Value = serde_json::from_str(&f.get("first.vcd.json")).unwrap();
    assert_eq!(index["signals"][0]["instance"], "top.u");
    assert_eq!(index["signals"][0]["definition"], "gate");
    assert_eq!(index["config"], "first");
    assert!(index["plan"].is_string());
    let mut verify = args.to_vec();
    verify.push("--check");
    verify[2] = "second";
    f.reject(&verify, "E_STALE");
    verify[2] = "first";
    let leaf = f.get("leaf.xum");
    f.put("leaf.xum", &format!("// shifted\n{leaf}"));
    f.reject(&verify, "E_STALE");
    f.put("leaf.xum", &leaf);
    f.put("rows.jsonl", &format!("{rows}{{\"inputs\":{{\"a\":1}}}}\n"));
    f.reject(&verify, "E_STALE");
    f.put("rows.jsonl", rows);
    f.report(&verify, 0);
}

#[cfg(feature = "static-generate")]
#[test]
fn source_indices_resolve_generated_scopes_and_local_bindings() {
    let f = Fixture::new("indices");
    f.put(
        "chain.xum",
        "module chain(in x:bit,out y:bit){
        for i in 2 {
            if i==0 {let d[i]=x} else {let d[i]=u[i-1].q}
            inst u[i]=invert(a=d[i])
        }
        drive y=u[1].q
    }",
    );
    f.put(
        "invert.xum",
        "module invert(in a:bit,out q:bit){drive q=!a}",
    );
    f.put("input", r#"{"inputs":{"x":1},"expect":{"y":1}}"#);
    let args = [
        "chain.xum",
        "--lib",
        "invert.xum",
        "--sim",
        "input",
        "--out",
        "picked.vcd",
    ];
    f.reject(
        &[&args[..], &["--probe", "chain.u[2].q"]].concat(),
        "E_PROBE",
    );
    f.report(
        &[
            &args[..],
            &[
                "--probe",
                "chain.u[0].q",
                "--probe",
                "chain.u[1].q",
                "--probe",
                "chain.d[1]",
            ],
        ]
        .concat(),
        0,
    );
    let vcd = f.get("picked.vcd");
    assert!(vcd.ends_with("#1\n0v0\n1v1\n0v2\n"), "{vcd}");
    let index: Value = serde_json::from_str(&f.get("picked.vcd.json")).unwrap();
    let right = &index["signals"][1];
    assert_eq!(right["instance"], "chain.u[1]");
    assert_eq!(right["signal"], "chain.u$gen$1.q");
    assert_eq!(right["source"]["file"], "invert.xum");
}

#[test]
fn unchanged_selected_bits_are_not_proof_of_an_unchanged_source_snapshot() {
    let f = Fixture::new("identity");
    f.put(
        "table.xum",
        "module lookup[W:pos=8](in clk:clock,in rst:bit,out y:uint[W]){
        sync rising(clk) reset high(rst){
            rom words:uint[W] depth 2 init IMAGE
            port value=read_now(words,0)
            drive y=value
        }
    }",
    );
    f.put("input", r#"{"inputs":{"rst":1},"expect":{"y":1}}"#);
    f.put("clock.xumt", "timing for lookup { clock clk = 20ns }");
    f.put("data.hex", "01\n02\n");
    let args = [
        "table.xum",
        "--timing",
        "clock.xumt",
        "--image",
        "IMAGE=data.hex",
        "--sim",
        "input",
        "--probe",
        "y[1:0]",
        "--out",
        "part.vcd",
    ];
    let check = [&args[..], &["--check"]].concat();
    f.report(&args, 0);
    let vcd = f.get("part.vcd");
    assert!(vcd.ends_with("#1\nb01 v0\n"), "{vcd}");
    for (file, changed) in [
        ("data.hex", "01\n03\n"),
        ("clock.xumt", "timing for lookup { clock clk = 25ns }"),
        ("part.vcd", vcd.strip_suffix("b01 v0\n").unwrap()),
    ] {
        let original = f.get(file);
        f.put(file, changed);
        f.reject(&check, "E_STALE");
        f.put(file, &original);
        f.report(&check, 0);
    }
    f.reject(&[&check[..], &["-P", "W=7"]].concat(), "E_STALE");
    let mut index: Value = serde_json::from_str(&f.get("part.vcd.json")).unwrap();
    index["signals"][0]["source"]["line"] = json!(27);
    f.put("part.vcd.json", &index.to_string());
    f.reject(&check, "E_STALE");
}

#[test]
fn wave_cannot_create_a_second_library_or_block_its_path() {
    let f = Fixture::new("library");
    for name in ["first/common", "other/common", "empty"] {
        fs::create_dir_all(f.0.join(name)).unwrap();
    }
    f.put(
        "first/common/logic.xum",
        r#"library logic { export wire_cell from "wire_cell.xum" }"#,
    );
    f.put(
        "first/common/wire_cell.xum",
        "module wire_cell(in d:bit,out q:bit){drive q=d}",
    );
    f.put(
        "pass.xum",
        "import common.logic as cells
        module passthrough(in d:bit,out q:bit){inst u=cells.wire_cell(d=d) drive q=u.q}",
    );
    f.put("pins", r#"{"inputs":{"d":1},"expect":{"q":1}}"#);
    let args = [
        "pass.xum",
        "--library-root",
        "first",
        "--library-root",
        "other",
        "--library-root",
        "empty",
        "--sim",
        "pins",
        "--out",
    ];
    for name in ["other/common/logic.xum", "empty/common"] {
        f.reject(&[&args[..], &[name]].concat(), "library candidate");
        assert!(!f.0.join(name).exists());
    }
    f.report(&[&args[..], &["ordinary.vcd"]].concat(), 0);
}
