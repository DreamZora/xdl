use serde_json::{json, Value};
use std::io::Write;
use std::process::{Command, Output, Stdio};

const BLINK: &str = "examples/blink/next.xum";
const ADDER: &str = "examples/adder/next.xum";

fn run(source: &str, options: &[&str], rows: &str) -> Output {
    replay(source, options, "--sim", rows)
}

fn replay(source: &str, options: &[&str], mode: &str, rows: &str) -> Output {
    let mut proc = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .arg(source)
        .args(options)
        .args([mode, "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    proc.stdin
        .take()
        .unwrap()
        .write_all(rows.as_bytes())
        .unwrap();
    proc.wait_with_output().unwrap()
}

fn success(output: Output) -> Vec<Value> {
    assert!(output.status.success(), "{output:?}");
    String::from_utf8(output.stdout)
        .unwrap()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect()
}

fn failure(output: Output, code: &str) -> String {
    assert!(output.status.code().is_some_and(|n| n != 0), "{output:?}");
    let error = String::from_utf8(output.stderr).unwrap();
    assert!(error.contains(code), "{error}");
    for line in String::from_utf8(output.stdout).unwrap().lines() {
        assert!(
            serde_json::from_str::<Value>(line)
                .unwrap()
                .get("status")
                .is_none(),
            "{line}"
        );
    }
    error
}

#[test]
fn implicit_edges_reset_and_checked_count() {
    let result = success(run(
        BLINK,
        &["-P", "CLK_HZ=2"],
        r#"{"inputs":{"rst":1}}
{"inputs":{"rst":0},"before":{"led":0},"expect":{"led":1}}
{"inputs":{"rst":1},"before":{"led":1},"expect":{"led":0}}
"#,
    ));
    assert_eq!(
        result,
        [
            json!({"sample":1,"before":null,"after":{"led":0}}),
            json!({"sample":2,"before":{"led":0},"after":{"led":1}}),
            json!({"sample":3,"before":{"led":1},"after":{"led":0}}),
            json!({"engine":"interpreter","status":"ok","samples":3,"checked":2}),
        ]
    );
}

#[test]
fn decimal_vectors_survive_host_width_and_missing_final_newline() {
    let result = success(run(
        ADDER,
        &["-P", "W=129"],
        r#"{"inputs":{"a":340282366920938463463374607431768211456,"b":7,"cin":1}}"#,
    ));
    assert_eq!(result.len(), 2);
    assert_eq!(result[0]["before"], Value::Null);
    assert_eq!(
        result[0]["after"]["sum_out"].to_string(),
        "340282366920938463463374607431768211464"
    );
    assert_eq!(result[1]["checked"], 0);
}

#[test]
fn first_difference_precedes_later_bad_data() {
    let msg = failure(
        run(
            BLINK,
            &[],
            r#"{"inputs":{"rst":1}}
{"inputs":{"rst":0},"before":{"led":1},"expect":{"led":1}}
INVALID
"#,
        ),
        "E_MISMATCH",
    );
    assert!(msg.contains("next.xum:13:21:"), "{msg}");
    assert!(
        msg.contains("sample 2 phase=before signal=led expected=1 actual=0 inputs="),
        "{msg}"
    );
}

#[test]
fn bad_rows_are_never_successful() {
    for row in [
        "",
        "{}",
        r#"[{"rst":1}]"#,
        r#"{"inputs":{"rst":1},"before":{"led":0}}"#,
        r#"{"inputs":{"rst":1},"expect":null}"#,
        r#"{"inputs":{"rst":1},"expect":{"led":0,"led":1}}"#,
        r#"{"inputs":{"rst":1},"expect":{"led":-1}}"#,
        r#"{"inputs":{"rst":1,"rst":1}}"#,
        r#"{"inputs":{"rst":1},"inputs":{"rst":1}}"#,
        r#"{"inputs":{"rst":1},"typo":{}}"#,
        r#"{"inputs":{"rst":1,"clk":0}}"#,
        r#"{"inputs":{"rst":2}}"#,
        r#"{"inputs":{"rst":"X"}}"#,
        r#"{"inputs":{"rst":true}}"#,
        r#"{"inputs":{"rst":1.0}}"#,
        r#"{"inputs":{"rst":1},"expect":{}}"#,
        r#"{"inputs":{"rst":1},"expect":{"led":2}}"#,
        r#"{"inputs":{"rst":1},"expect":{"led":0,"extra":0}}"#,
        "{\"inputs\":{\"rst\":1}}\n{",
    ] {
        failure(run(BLINK, &[], row), "E_VECTOR");
    }
    failure(
        run(BLINK, &[], r#"{"inputs":{"rst":0}}"#),
        "E_UNINITIALIZED",
    );
    failure(
        run("examples/clocks/level.xum", &[], r#"{"inputs":{}}"#),
        "E_TARGET",
    );
}

#[test]
fn simulation_and_export_are_mutually_exclusive() {
    for options in [
        &["--emit", "sv"][..],
        &["--no-source-comments"],
        &["--sim-rtl"],
        &["-o", "./"],
    ] {
        let out = run(BLINK, options, "");
        assert!(!out.status.success());
        assert!(String::from_utf8(out.stderr).unwrap().contains("--sim"));
    }
}

const HIGH: &str = "examples/clocks/high.xum";

#[test]
fn unknown_event_is_observed_and_checked() {
    let result = success(replay(
        HIGH,
        &[],
        "--events",
        r#"{"inputs":{"gate":0,"d":1},"expect":{"q":null}}
{"inputs":{"gate":1,"d":1}}
{"inputs":{"gate":0,"d":0},"expect":{"q":1}}"#,
    ));
    assert_eq!(
        result,
        [
            json!({"event":1,"after":{"q":null}}),
            json!({"event":2,"after":{"q":1}}),
            json!({"event":3,"after":{"q":1}}),
            json!({"engine":"interpreter","status":"ok","events":3,"checked":2}),
        ]
    );
    for (gate, want, got) in [(0, "0", "null"), (1, "null", "1")] {
        let text = format!(
            r#"{{"inputs":{{"gate":{gate},"d":1}},"expect":{{"q":{want}}}}}
INVALID"#
        );
        let err = failure(replay(HIGH, &[], "--events", &text), "E_MISMATCH");
        assert!(
            err.contains(&format!(
                "event 1 signal=q expected={want} actual={got} inputs="
            )),
            "{err}"
        );
    }
}

#[test]
fn event_numbers_keep_arbitrary_precision() {
    let result = success(replay(
        ADDER,
        &["-P", "W=129"],
        "--events",
        r#"{"inputs":{"a":340282366920938463463374607431768211456,"b":7,"cin":1},"expect":{"sum_out":340282366920938463463374607431768211464,"carry":0}}"#,
    ));
    assert_eq!(
        result[0]["after"]["sum_out"].to_string(),
        "340282366920938463463374607431768211464"
    );
}

#[test]
fn event_schema_is_strict() {
    for row in [
        "",
        r#"[{"rst":1,"clk":0}]"#,
        r#"{"inputs":{"rst":1}}"#,
        r#"{"inputs":{"rst":null,"clk":0}}"#,
        r#"{"inputs":{"rst":1,"clk":2}}"#,
        r#"{"inputs":{"rst":1,"clk":0,"clk":1}}"#,
        r#"{"inputs":{"rst":1,"clk":0},"before":{"led":null}}"#,
        r#"{"inputs":{"rst":1,"clk":0},"expect":null}"#,
        r#"{"inputs":{"rst":1,"clk":0},"expect":{}}"#,
        r#"{"inputs":{"rst":1,"clk":0},"expect":{"led":2}}"#,
        r#"{"inputs":{"rst":1,"clk":0},"expect":{"led":"x"}}"#,
        r#"{"inputs":{"rst":1,"clk":0},"expect":{"led":null,"extra":null}}"#,
        r#"{"inputs":{"rst":1,"clk":0},"expect":{"led":null,"led":null}}"#,
        r#"{"inputs":{"rst":1,"clk":0},"expect":{"led":null},"expect":{"led":null}}"#,
    ] {
        failure(replay(BLINK, &[], "--events", row), "E_VECTOR");
    }
    failure(
        run(BLINK, &[], r#"{"inputs":{"rst":1},"expect":{"led":null}}"#),
        "E_VECTOR",
    );
}

#[test]
fn explicit_clocks_are_a_separate_mode() {
    for options in [
        &["--events", "-"][..],
        &["--sim", "-"],
        &["--emit", "sv"],
        &["--no-source-comments"],
        &["--sim-rtl"],
        &["-o", "./"],
    ] {
        failure(replay(BLINK, options, "--events", ""), "--events");
    }
}

#[test]
fn event_file_in_an_empty_environment() {
    let result = success(
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .args([
                "examples/clocks/level.xum",
                "--events",
                "examples/clocks/level.jsonl",
            ])
            .output()
            .unwrap(),
    );
    assert_eq!(result.len(), 60);
    assert_eq!(
        result[58],
        json!({"event":59,"after":{"held_out":0,"seen_out":0}})
    );
    assert_eq!(
        result[59],
        json!({"engine":"interpreter","status":"ok","events":59,"checked":59})
    );
}

#[test]
fn slot_order_drives_diagnostics_but_json_keys_remain_sorted() {
    let row = r#"{"inputs":{"a":255,"b":2,"cin":0}}"#;
    let bad = r#"{"inputs":{"a":255,"b":2,"cin":0},"expect":{"carry":0,"sum_out":2}}"#;
    for opts in [&[][..], &["--batch-size", "4"]] {
        for mode in ["--sim", "--events"] {
            let result = replay(ADDER, opts, mode, &format!("{row}\n{bad}\n"));
            let (prefix, where_) = if mode == "--sim" {
                (
                    r#"{"after":{"carry":1,"sum_out":1},"before":null,"sample":1}"#,
                    "sample 2 phase=after",
                )
            } else {
                (r#"{"after":{"carry":1,"sum_out":1},"event":1}"#, "event 2")
            };
            assert_eq!(result.stdout, format!("{prefix}\n").as_bytes());
            failure(
                result,
                &format!("E_MISMATCH: {where_} signal=sum_out expected=2 actual=1"),
            );
        }
    }
}
