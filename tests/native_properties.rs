use serde_json::{json, Value};
use std::{
    io::Write,
    process::{Command, Stdio},
};

const QUEUE: &str = "experiments/stage118/cases/dispatch.xum";
const TICKETS: &str = include_str!("../experiments/stage118/tickets.jsonl");
const ORDER: &str =
    "--ordered issue_id retire_id --accept accepted --deliver retired --cancel clear";

fn run(design: &str, options: &str, input: &str, status: i32) -> Value {
    let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .args(["properties", design])
        .args(options.split_ascii_whitespace())
        .env_clear()
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(input.as_bytes())
        .unwrap();
    let result = child.wait_with_output().unwrap();
    assert_eq!(result.status.code(), Some(status), "{options}: {result:?}");
    serde_json::from_slice(&result.stdout).unwrap()
}

#[test]
fn transfer_counts_and_pre_edge_history_are_not_level_checks() {
    let pass = run(
        QUEUE,
        &format!("{ORDER} --sim - --within 3 --probe dispatch.count"),
        TICKETS,
        0,
    );
    assert_eq!(pass["accepted"], 2);
    assert_eq!(pass["delivered"], 2);
    let probes = &pass["probes"];
    assert_eq!(probes["engine"], "interpreter");
    let count = probes["samples"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| r["after"]["dispatch.count"].as_u64().unwrap())
        .collect::<Vec<_>>();
    assert_eq!(count, [0, 1, 2, 1, 0, 0]);
    assert_eq!(probes["samples"][3]["before"]["dispatch.count"], 2);
    let truncated = TICKETS.lines().take(4).collect::<Vec<_>>().join("\n");
    let pending = run(QUEUE, &format!("{ORDER} --sim -"), &truncated, 3);
    assert_eq!(pending["status"], "pending");
    assert_eq!(pending["pending"], json!([9]));
    let fail = run(QUEUE, &format!("{ORDER} --within 1 --sim -"), TICKETS, 1);
    assert_eq!(
        fail["first"],
        json!({"expected":3,"actual":null,"signal":"retire_id","triggered_at":2,
        "sample":3,"phase":"before","reason":"deadline"})
    );
    assert_eq!(fail["inputs"].as_array().unwrap().len(), 3);
    assert_eq!(fail["trace"]["rows"][0]["path"], "dispatch.retire_id");
    let hold = run(
        QUEUE,
        "--stable offered grant retire_id --sim -",
        TICKETS,
        0,
    );
    assert_eq!(hold["checked"], 1);
    let cover = run(QUEUE, "--cover accepted retired --sim -", TICKETS, 3);
    assert_eq!(cover["status"], "not_triggered");
}

#[test]
fn a_bad_premise_never_filters_an_assertion() {
    let base = "--assert retire_id --trigger retired --assume grant --sim -";
    let result = run(QUEUE, &format!("{base} --equals 3"), TICKETS, 1);
    assert_eq!(result["status"], "counterexample");
    assert_eq!(result["assumption_failure"]["sample"], 2);
    assert_eq!(result["first"]["sample"], 5);
    assert_eq!(result["first"]["actual"], 9);
    let premise = run(
        QUEUE,
        "--assert retired --trigger grant --trigger offered --assume grant --sim -",
        TICKETS,
        1,
    );
    assert_eq!(premise["status"], "assumption_failed");
    assert_eq!(premise["checked"], 2);
    assert_eq!(premise["first"]["sample"], 2);
}

#[test]
fn pauses_preserve_obligations_while_low_enable_cancels_them() {
    let paused = run(
        QUEUE,
        "--trigger accepted --response retired --pause offered --within 1 --sim -",
        TICKETS,
        1,
    );
    assert_eq!(paused["first"]["sample"], 6);
    assert_eq!(paused["first"]["triggered_at"], 2);
    let rule = "--trigger trip --response closed --within 2 --sim experiments/stage109/guard.jsonl";
    let guard = "experiments/stage109/guard.xum";
    let fail = run(guard, rule, "", 1);
    assert_eq!(fail["first"]["sample"], 4);
    assert_eq!(fail["trace"]["rows"][0]["driver"]["line"], 8);
    let pass = run(guard, &format!("{rule} --enable run"), "", 0);
    assert_eq!(pass["premise_lost"], 1);
    assert_eq!(pass["fulfilled"], 2);
    assert_eq!(pass["cancelled"], 1);
}

#[test]
fn independent_domains_age_only_at_receipt_edges() {
    let mut input = String::new();
    for n in 0..24 {
        for (a, b) in [(0, 1), (1, i32::from((6..=8).contains(&n)))] {
            let row = json!({"inputs":{"clk_src":a,"clk_dst":b,"rst_n":i32::from(n!=0 && n!=15),
                "valid_in":i32::from(matches!(n,5|6|14|20)),"data_in":2*n,"ready_out":1}});
            input.push_str(&format!("{row}\n"));
        }
    }
    let fifo = "examples/storage/async_fifo.xum";
    let base="--ordered data_in data_out --accept valid_in ready_in --deliver valid_out ready_out --events - --domain src";
    let bad = run(fifo, base, "", 2);
    assert!(bad["error"].as_str().unwrap().contains("domain dst"));
    let rule = format!("{base} --deliver-domain dst");
    let reset = run(fifo, &format!("{rule} --cancel rst_n"), "", 2);
    assert!(reset["error"].as_str().unwrap().contains("omit --cancel"));
    let fail = run(fifo, &format!("{rule} --within 2"), &input, 1);
    assert_eq!(fail["first"]["sample"], 22);
    assert_eq!(fail["first"]["expected"], 10);
    assert_eq!(fail["trace"]["event"], 22);
    assert_eq!(fail["trace"]["active"].as_array().unwrap().len(), 2);
    let pass = run(fifo, &format!("{rule} --within 4"), &input, 0);
    assert_eq!(pass["accepted"], 4);
    assert_eq!(pass["delivered"], 3);
    assert_eq!(pass["cancelled"], 1);
    assert_eq!(pass["issue_edges"], 18);
    assert_eq!(pass["delivery_edges"], 15);
    assert_eq!(pass["pending"], json!([]));
}

#[test]
fn unknown_controls_are_not_coerced_to_zero() {
    let result = run(
        "examples/clocks/phases.xum",
        "--events - --domain up --assert a_q --equals 0 --probe TwoPhases.first",
        "{\"inputs\":{\"clk\":0,\"a\":0,\"b\":1}}\n{\"inputs\":{\"clk\":1,\"a\":1,\"b\":1}}\n",
        5,
    );
    assert_eq!(result["status"], "unknown");
    assert_eq!(result["first"]["sample"], 2);
    assert_eq!(result["trace"]["active"][0]["domain"], "up");
    assert_eq!(
        result["probes"]["samples"][1]["before"]["TwoPhases.first"],
        Value::Null
    );
    assert_eq!(
        result["probes"]["samples"][1]["after"]["TwoPhases.first"],
        1
    );
}

#[test]
fn reject_unused_flags_ambiguous_input_and_stale_probe_coordinates() {
    for flags in [
        "--assert retire_id --equals 16",
        "--cover clk",
        "--cover grant --within 3",
        "--past issue_id retired",
        "--stable offered grant",
        "--response retired --trigger issue",
        "--cover accepted --assert retired",
        "--assert retired --cancel rst",
    ] {
        let report = run(QUEUE, &format!("{flags} --sim -"), "", 2);
        assert_eq!(report["status"], "error");
    }
    for bad in [
        r#"[{"rst":1}]"#,
        r#"{"inputs":{"rst":0,"rst":1}}"#,
        r#"{"inputs":{"rst":true}}"#,
    ] {
        let result = run(QUEUE, "--sim - --assert retired", bad, 2);
        assert!(result["error"].as_str().unwrap().contains("E_VECTOR"));
    }
    let row =
        r#"{"inputs":{"rst":1,"valid":0,"code":0,"offset":0,"ready_binary":0,"ready_gray":0}}"#;
    let design = "examples/std/position_log.xum";
    let probe = "--library-root stdlib --sim - --probe position_log.readers.item[1]";
    let pass = run(design, probe, row, 0);
    assert_eq!(
        pass["probes"]["samples"][0]["after"]["position_log.readers.item[1]"],
        0
    );
    let fail = run(
        design,
        &format!("{probe} --probe position_log.readers.item$gen$1"),
        row,
        2,
    );
    assert!(fail["error"].as_str().unwrap().contains("duplicate probe"));
}
