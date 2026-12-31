//! Compare logical changes through the public executable, not IR node numbers.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Inputs(PathBuf);

impl Inputs {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi-diff-{name}-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    fn write(&self, name: &str, text: &str) -> String {
        let path = self.0.join(name);
        fs::write(&path, text).unwrap();
        path.into_os_string().into_string().unwrap()
    }
}

impl Drop for Inputs {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn run(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("diff")
        .args(args)
        .output()
        .unwrap()
}

fn report(args: &[&str]) -> Value {
    let output = run(&[args, &["--json"]].concat());
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["format"], "xumi-diff-v1");
    result
}

#[test]
fn rename_comment_and_order_of_local_aliases_do_not_change_wiring() {
    let files = Inputs::new("aliases");
    let old = files.write(
        "old.xum",
        "module A(in a:bit,in b:bit,out y:bit){let left=a let right=b drive y=left & right}",
    );
    let new=files.write("diff","// new source\nmodule B(in a:bit,in b:bit,out y:bit){let rhs=b let lhs=a drive y=lhs & rhs}");
    let result = report(&[&old, &new]);
    assert_eq!(result["changed"], false);
    assert_eq!(result["changes"], json!([]));
    // A file named "diff" was already a valid positional input.
    let plain = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .current_dir(&files.0)
        .args(["diff", "--emit", "signature"])
        .output()
        .unwrap();
    assert!(plain.status.success());
    assert_eq!(
        serde_json::from_slice::<Value>(&plain.stdout).unwrap()["module"],
        "B"
    );
}

#[test]
fn comparison_follows_shared_leaves_and_respects_per_side_files() {
    let files = Inputs::new("shared");
    let top = files.write(
        "main.xum",
        "module T(in a:bit, in b:bit,out y:bit){
        inst p = pick(x=a,z=b) inst q = pick(x=b,z=a) drive y=p.y & q.y
    }",
    );
    let leaf = "module pick(in x:bit,in z:bit,out y:bit){drive y=x}";
    let left = files.write("a.xum", leaf);
    let right = files.write("b.xum", &leaf.replace("y=x", "y=z"));
    let r = report(&[
        &top, &top, "--old", "--lib", &left, "--new", "--lib", &right,
    ]);
    assert_eq!(r["old"], r["new"]);
    let changes = r["changes"].as_array().unwrap();
    assert_eq!(changes.len(), 2);
    for (change, path) in changes.iter().zip(["T.p.y", "T.q.y"]) {
        assert_eq!(change["kind"], "driver");
        assert_eq!(change["path"], path);
        assert_eq!(change["old"]["source"], left);
        assert_eq!(change["new"]["source"], right);
        assert_ne!(change["old"]["drive"], change["new"]["drive"]);
    }
    let swapped = files.write(
        "swap.xum",
        &fs::read_to_string(&top)
            .unwrap()
            .replace("x=a,z=b", "z=a,x=b"),
    );
    let swaps = report(&[&top, &swapped, "--lib", &left]);
    for (i, pin) in ["T.p.x", "T.p.z"].iter().enumerate() {
        assert_eq!(swaps["changes"][i]["path"], *pin);
        assert_eq!(swaps["changes"][i]["kind"], "connection");
    }
}

#[test]
fn long_expression_keeps_the_difference_even_if_both_previews_are_truncated() {
    let files = Inputs::new("long");
    let design = |first: &str| {
        let mut text = format!("module T(in x:bit,in z:bit,out y:bit){{let t0={first}\n");
        for i in 0..48 {
            text.push_str(&format!("let t{}=t{i} ^ t{i}\n", i + 1));
        }
        text.push_str("drive y=t48}");
        text
    };
    let x = files.write("x.xum", &design("x"));
    let z = files.write("z.xum", &design("z"));
    let result = report(&[&x, &z]);
    let change = &result["changes"][0];
    assert_eq!(change["kind"], "driver");
    assert_eq!(change["old"]["drive_difference"], "x:Bit");
    assert_eq!(change["new"]["drive_difference"], "z:Bit");
}

#[test]
fn clock_edge_external_period_and_first_changed_rom_word_are_reported() {
    let edge = report(&["examples/clocks/rising.xum", "examples/clocks/falling.xum"]);
    assert_eq!(edge["changes"][0]["kind"], "clock");
    let top = "examples/blink/next.xum";
    let periods = report(&[
        top,
        top,
        "--old",
        "--timing",
        "examples/timing/board50.xumt",
        "--new",
        "--timing",
        "examples/timing/board100.xumt",
        "-P",
        "CLK_HZ=100_000_000",
    ]);
    assert_eq!(periods["changes"][0]["kind"], "clock_constraint");
    assert_eq!(periods["changes"][0]["new"]["period_ns"], "10");
    let files = Inputs::new("rom");
    let rom = "examples/storage/rom.xum";
    let selected = |hex: &str| {
        report(&[
            rom,
            rom,
            "--old",
            "--image",
            "CODE=examples/storage/rom.hex",
            "--new",
            "--image",
            &format!("CODE={}", files.write("data.hex", hex)),
        ])
    };
    assert_eq!(selected("0A\na5\nFF\n")["changed"], false);
    let memory = selected("0a\n42\nff\n");
    let change = &memory["changes"][0];
    assert_eq!(change["kind"], "memory");
    assert_eq!(
        change["new"]["first_difference"],
        json!({"address":1,"value":"66"})
    );
}

#[test]
fn no_partial_report_on_failure_and_no_implicit_project_discovery() {
    let project = Inputs::new("project");
    let path = project.write(
        "top.xum",
        "import std.flow
        module T(in clk:clock,in rst:bit,in v:bit,in d:uint[8],out q:uint[8]){
            sync rising(clk) reset high(rst){
                inst slot=flow.stored(clk=clk,rst=rst,valid_in=v,data_in=d,ready_out=1)
                drive q=slot.data_out
            }
        }",
    );
    let top = path.as_str();
    let fail = |args: &[&str], reason: &str| {
        let result = run(args);
        assert_eq!(result.status.code(), Some(1));
        assert!(result.stdout.is_empty());
        let error = String::from_utf8(result.stderr).unwrap();
        assert!(error.contains(reason), "{error}");
    };
    fail(
        &[top, top, "--json", "--old", "--library-root", "stdlib"],
        "new: ",
    );
    fail(&[top, top, "-P", "W=3", "--old", "-P", "W=4"], "E_PARAM");
    fail(&[top, top, "--new", "--new"], "duplicate --new");
    fail(&[top, top, "--device", "foo"], "unexpected argument");
    assert_eq!(
        report(&[top, top, "--library-root", "stdlib"])["changed"],
        false
    );
}

#[test]
#[cfg(feature = "full-product")]
fn extension_behavior_is_part_of_the_logical_graph() {
    let bank = "examples/stage54bind/Bank.xum";
    assert_eq!(
        report(&[bank, bank, "--extension", "examples/stage54bind/local"])["changed"],
        false
    );
}

#[test]
fn display_highlights_differing_register_shifts() {
    let out = run(&[
        "experiments/stage113/synth/axis/old.xum",
        "experiments/stage113/synth/axis/new.xum",
        "--lib",
        "experiments/stage113/synth/axis/sample_word.xum",
    ]);
    assert!(out.status.success());
    let text = String::from_utf8(out.stdout).unwrap();
    assert!(text.contains("register_bits: 17 -> 25 (+8)"));
    assert!(text.contains("latency axis_pair.pan_cmd"));
    assert!(text.contains("check alignment"));
}
