//! Exercise the same checked IR and JSON stream a user pipes to xumi ranges.
use serde_json::{json, Value};
use std::io::Write;
use std::process::{Command, Stdio};

fn ir(source: &str) -> Value {
    xumi::dump(&xumi::compile("probe.xum", source, &Default::default()).unwrap())
}

fn run(graph: &Value, args: &[&str], code: i32) -> Value {
    let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .args(["ranges", "-"])
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    write!(child.stdin.take().unwrap(), "{graph}").unwrap();
    let output = child.wait_with_output().unwrap();
    assert_eq!(output.status.code(), Some(code), "{args:?}: {output:?}");
    if code == 2 {
        assert!(output.stdout.is_empty());
        assert!(output.stderr.starts_with(b"E_RANGE_INPUT:"));
        return Value::Null;
    }
    assert!(output.stderr.is_empty());
    serde_json::from_slice(&output.stdout).unwrap()
}

#[test]
fn widening_cannot_fix_a_carry_already_lost_in_hardware() {
    let graph = ir("module A(in x:uint[3], in gate:bit, out y:uint[3]) {
        let incr=x +% 1
        drive y=gate ? incr : x
    }");
    let report = run(&graph, &["y", "--bits", "4"], 1);
    assert_eq!(report["checked"], 16);
    assert_eq!(report["overflows"], 1);
    let w = &report["witness"];
    assert_eq!(w["inputs"], json!({"x":7,"gate":1}));
    assert_eq!(w["at"]["line"], 2);
    assert_eq!(w["exact"], 8);
    assert_eq!(w["encoded"], 8);
    assert_eq!(w["actual"], 0);
    let wrap = run(&graph, &["y", "--intentional-wrap"], 0);
    assert_eq!(wrap["status"], "intentional_wrap");
    assert_eq!(wrap["witness"]["actual"], 0);
    let low = run(
        &graph,
        &["y", "--assume", "gate=0:0", "--allowed", "0:4"],
        1,
    );
    assert_eq!(low["witness"]["exact"], 5);
    assert_eq!(low["overflows"], 0);
}

#[test]
fn typed_mixed_project_and_legacy_unsigned_product_use_the_same_bits() {
    let source = "module A(in x:sint[3], in y:sint[2], out p:sint[5]) { drive p=smul(x,y) }";
    let plain = ir(&source.replace("sint", "uint"));
    let signed = ir(source);
    let graph = json!({"format":"xumi-project-v2","top":"typed","definitions":{
        "typed":signed,"unsigned":plain
    }});
    let typed = run(&graph, &["p", "--bits", "4"], 1);
    assert_eq!(typed["bound"], json!([-6, 8]));
    assert_eq!(typed["overflows"], 1);
    assert_eq!(typed["witness"]["inputs"], json!({"x":-4,"y":-2}));
    let raw = run(&plain, &["p", "--bits", "4"], 1);
    assert_eq!(raw["bound"], json!([0, 31]));
    assert_eq!(raw["overflows"], 10);
    let legacy = run(&plain, &["p", "--signed", "--bits", "4"], 1);
    assert_eq!(typed, legacy);
}

#[test]
fn rounding_negative_halves_uses_floor_quotient_and_nearest_even() {
    let graph = ir("module A(in n:sint[4],out y:sint[3]) {
        drive y=as_sint(slice(n,3,1))
    }");
    let r = run(
        &graph,
        &["y", "--round-even", "n:1", "--assume", "n=-3:-1"],
        1,
    );
    assert_eq!(r["round_even"]["ties"], 2);
    assert_eq!(r["round_even"]["mismatches"], 1);
    assert_eq!(r["round_even"]["max_abs_error"], json!([1, 2]));
    assert_eq!(r["witness"]["numerator"], -1);
    assert_eq!(r["witness"]["expected"], 0);
    assert_eq!(r["witness"]["reason"], "rounding mismatch");
}

#[test]
fn neither_exhausted_budget_nor_intermediate_loss_produces_partial_bounds() {
    let graph = ir("module A(in x:uint[3],in gate:bit,out y:uint[2]){
        let sum=x +% 1
        drive y=gate ? slice(sum,2,1) : 0
    }");
    let limited = run(&graph, &["y", "--limit", "15"], 3);
    assert_eq!(limited["points"], 16);
    assert_eq!(limited["checked"], 0);
    assert!(limited.get("bound").is_none());
    let unknown = run(&graph, &["y", "--allowed", "0:0"], 3);
    assert_eq!(unknown["checked"], 15);
    assert_eq!(unknown["inputs"], json!({"gate":1,"x":7}));
    assert_eq!(unknown["reason"], "intermediate wrap");
    assert!(unknown.get("bound").is_none() && unknown.get("witness").is_none());
    let safe = run(&graph, &["y", "--assume", "gate=0:0"], 0);
    assert_eq!(safe["bound"], json!([0, 0]));
}

#[test]
fn beyond_host_width_preserves_point_counts_and_concrete_values() {
    let graph = ir("module A(in x:uint[129],out y:uint[129]){ drive y=x }");
    let limited = run(&graph, &["y"], 3);
    let n = "680564733841876926926749214863536422912";
    assert_eq!(limited["points"].to_string(), n);
    let max = "680564733841876926926749214863536422911";
    let r = run(
        &graph,
        &["y", "--assume", &format!("x={max}:{max}"), "--bits=1"],
        1,
    );
    assert_eq!(r["witness"]["actual"].to_string(), max);
}

#[test]
fn bad_requests_and_corrupt_ir_are_input_errors() {
    let mut graph = ir("module A(in x:uint[3],out y:uint[3]){ drive y=x +% 1 }");
    for args in [
        &["x"][..],
        &["y", "--assume", "x=0:8"],
        &["y", "--intentional-wrap", "--bits", "2"],
        &["y", "--round-even", "z:1"],
        &["y", "--unsigned", "typo"],
    ] {
        run(&graph, args, 2);
    }
    // These options fail before stdin is opened. Supplying a graph races
    // the child's exit and can turn a correct rejection into BrokenPipe.
    for (args, expected) in [
        (
            &["y", "--assume", "x=1:1", "--assume", "x=2:2"][..],
            "duplicate assumption for x",
        ),
        (
            &["y", "--limit", "0"][..],
            "expected positive enumeration limit",
        ),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .args(["ranges", "-"])
            .args(args)
            .stdin(Stdio::null())
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(2));
        assert!(output.stdout.is_empty());
        assert_eq!(
            String::from_utf8(output.stderr).unwrap().trim(),
            format!("E_RANGE_INPUT: {expected}")
        );
    }
    let id = graph["signals"]["y"]["drive"].as_u64().unwrap() as usize;
    graph["nodes"][id]["args"][0] = json!(id);
    run(&graph, &["y"], 2);
    graph["nodes"][id]["args"][0] = json!(100);
    run(&graph, &["y"], 2);
    graph["nodes"][id]["args"] = json!([]);
    run(&graph, &["y"], 2);
}
