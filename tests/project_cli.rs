use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::process::{Command, Output, Stdio};

const TOP: &str = "examples/hierarchy/Pair.xum";
const LANE: &str = "examples/hierarchy/Lane.xum";
const LEAF: &str = "examples/counter/next.xum";
const PAIR: &[&str] = &[TOP, "--lib", LANE, "--lib", LEAF];

fn command(args: &[&str]) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.env_clear().args(args);
    cmd
}

fn failure(out: Output, code: &str) -> String {
    assert_eq!(out.status.code(), Some(1), "{out:?}");
    assert!(out.stdout.is_empty(), "{out:?}");
    let text = String::from_utf8(out.stderr).unwrap();
    assert!(text.contains(code), "{text}");
    text.trim_end().to_owned()
}

fn exchange(args: &[&str], mode: &[&str], lines: &str, exit: i32) -> Vec<Value> {
    let mut child = command(args)
        .args(mode)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(lines.as_bytes())
        .unwrap();
    let out = child.wait_with_output().unwrap();
    assert_eq!(out.status.code(), Some(exit), "{out:?}");
    assert!(out.stderr.is_empty(), "{out:?}");
    String::from_utf8(out.stdout)
        .unwrap()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect()
}

#[test]
fn project_binding_is_independent_of_library_order() {
    for mode in ["ir", "signature", "sv", "v", "rtl"] {
        let run = |args: &[&str]| command(args).args(["--emit", mode]).output().unwrap();
        let out = run(PAIR);
        assert!(out.status.success() && !out.stdout.is_empty(), "{out:?}");
        assert_eq!(out, run(&[TOP, "--lib", LEAF, "--lib", LANE]));
    }
    failure(
        command(&[TOP, "--lib", LANE, "--lib", LANE])
            .output()
            .unwrap(),
        "E_MODULE",
    );
    let missing = failure(command(&[TOP]).output().unwrap(), "E_MODULE");
    let rows = exchange(&[TOP], &["--session"], "{}", 1);
    assert_eq!(rows[0]["error"], missing);
    let timing = command(PAIR).args(["--emit", "timing"]).output().unwrap();
    assert!(timing.status.success(), "{timing:?}");
    let report: Value = serde_json::from_slice(&timing.stdout).unwrap();
    assert_eq!(report["unconstrained_clocks"], json!(["clk"]));
    assert_eq!(report["sta"], "not_run");
}

#[test]
fn session_replaces_overrides_and_reports_the_clean_error() {
    let cold = failure(
        command(PAIR).args(["-P", "W=33"]).output().unwrap(),
        "E_CONSTRAINT",
    );
    let rows = exchange(
        PAIR,
        &["--session"],
        r#"{}
{"params":{"W":33}}
{"emit":"ir"}
{"emit":"signature","params":{"W":16}}
{"emit":"signature"}
{"emit":"rtl","no_source_comments":true}
{"emit":"sv"}"#,
        1,
    );
    assert_eq!(rows.len(), 7);
    assert_eq!(rows[0]["top"], "Pair");
    assert_eq!(rows[0]["rebuilt"].as_array().unwrap().len(), 5);
    assert_eq!(rows[1], json!({"ok":false,"error":cold}));
    assert_eq!(rows[2]["ir"]["format"], "xumi-project-v1");
    assert_eq!(rows[2]["reused"].as_array().unwrap().len(), 5);
    assert_eq!(rows[3]["signature"]["parameters"]["W"], 16);
    assert_eq!(rows[3]["rebuilt"].as_array().unwrap().len(), 3);
    assert_eq!(rows[4]["signature"]["parameters"]["W"], 8);
    assert!(!rows[5]["rtl"].as_str().unwrap().contains("// xumi:"));
    assert!(rows[6]["sv"].as_str().unwrap().contains("// xumi:"));
}

#[test]
fn invalid_requests_do_not_poison_a_session() {
    let malformed = [
        "null",
        "[]",
        "[]{}",
        "{",
        r#"{"x":{}}"#,
        r#"{"params":null}"#,
        r#"{"emit":"check","emit":"ir"}"#,
        r#"{"params":{"W":1,"W":1}}"#,
        r#"{"params":{"W":-1}}"#,
        r#"{"params":{"W":2.0}}"#,
        r#"{"params":{"W":[true]}}"#,
        r#"{"params":{"W":"1"}}"#,
        r#"{"emit":"unknown"}"#,
        r#"{"emit":"ir","no_source_comments":true}"#,
    ];
    let lines = format!("{}\n{{}}\n", malformed.join("\n"));
    let rows = exchange(PAIR, &["--session"], &lines, 1);
    assert_eq!(rows.len(), malformed.len() + 1);
    for row in &rows[..malformed.len()] {
        assert_eq!(row["ok"], false);
        assert!(row["error"].as_str().unwrap().contains("E_REQUEST"));
    }
    assert_eq!(rows.last().unwrap()["ok"], true);
    for option in [
        ["-P", "W=8"],
        ["--emit", "sv"],
        ["--sim", "-"],
        ["--events", "-"],
        ["-o", "./"],
    ] {
        failure(
            command(PAIR)
                .arg("--session")
                .args(option)
                .output()
                .unwrap(),
            "--session",
        );
    }
}

#[test]
fn single_file_session_preserves_flat_ir_and_checks_the_board() {
    let args = &[
        "examples/blink/next.xum",
        "--timing",
        "examples/timing/board50.xumt",
    ];
    let rows = exchange(
        args,
        &["--session"],
        r#"{"emit":"ir"}
{"emit":"timing"}
{"emit":"signature"}"#,
        0,
    );
    assert_eq!(rows[0]["ir"]["format"], "xumi-ir-v1");
    assert_eq!(rows[1]["timing"]["clocks"][0]["period_ns"], "20");
    let out = command(args)
        .args(["--emit", "signature"])
        .output()
        .unwrap();
    assert!(out.status.success());
    assert_eq!(
        rows[2]["signature"],
        serde_json::from_slice::<Value>(&out.stdout).unwrap()
    );
    let out = command(args)
        .args(["-P", "CLK_HZ=100000000", "--emit", "signature"])
        .output()
        .unwrap();
    failure(out, "E_TIMING_CONFLICT");
}

#[test]
fn simulations_follow_independent_instance_enables() {
    let sim = exchange(
        PAIR,
        &["--sim", "-"],
        r#"{"inputs":{"rst":1,"en_a":0,"en_b":0}}
{"inputs":{"rst":0,"en_a":1,"en_b":0}}
{"inputs":{"rst":0,"en_a":0,"en_b":1}}"#,
        0,
    );
    let events = exchange(
        PAIR,
        &["--events", "-"],
        r#"{"inputs":{"clk":0,"rst":1,"en_a":0,"en_b":0}}
{"inputs":{"clk":1,"rst":1,"en_a":0,"en_b":0}}
{"inputs":{"clk":0,"rst":0,"en_a":1,"en_b":0}}
{"inputs":{"clk":1,"rst":0,"en_a":1,"en_b":0}}
{"inputs":{"clk":0,"rst":0,"en_a":0,"en_b":1}}
{"inputs":{"clk":1,"rst":0,"en_a":0,"en_b":1}}"#,
        0,
    );
    for (i, (a, b)) in [(0, 0), (1, 0), (1, 1)].into_iter().enumerate() {
        let expected = json!({"a":a,"b":b});
        assert_eq!(sim[i]["after"], expected);
        assert_eq!(events[2 * i + 1]["after"], expected);
    }
}

#[test]
fn output_cannot_overwrite_a_library() {
    let dir = std::env::temp_dir().join(format!("xumi-project-cli-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let lane = dir.join("lane.xum");
    fs::copy(LANE, &lane).unwrap();
    let err = command(&[TOP, "--lib", LEAF, "--lib"])
        .arg(&lane)
        .arg("-o")
        .arg(&lane)
        .output()
        .unwrap();
    failure(err, "overwrite input");
    assert_eq!(fs::read(lane).unwrap(), fs::read(LANE).unwrap());
    fs::remove_dir_all(dir).unwrap();
}

#[cfg(feature = "static-generate")]
#[test]
fn configuration_values_preserve_their_kind_in_cli_and_session() {
    let design = ["experiments/stage158params/count.xum"];
    let rows = exchange(
        &design,
        &["--session"],
        r#"{"params":{"N":0,"INVERT":false},"emit":"signature"}
{"params":{"N":true}}
{"params":{"INVERT":0}}
{"params":{"INVERT":true,"N":3},"emit":"signature"}"#,
        1,
    );
    assert_eq!(
        rows[0]["signature"]["parameters"],
        json!({"N":0,"INVERT":false})
    );
    for row in &rows[1..3] {
        assert!(row["error"].as_str().unwrap().contains("E_PARAM"));
    }
    let out = command(&design)
        .args(["-P", "INVERT=true", "-P", "N=3", "--emit", "signature"])
        .output()
        .unwrap();
    assert!(out.status.success());
    assert_eq!(
        serde_json::from_slice::<Value>(&out.stdout).unwrap(),
        rows[3]["signature"]
    );
    assert_eq!(
        rows[3]["signature"]["parameters"],
        json!({"N":3,"INVERT":true})
    );
}
