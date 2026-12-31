//! Batching may change when a trace appears, never its contents or first error.
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::process::{Command, Output, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

const BLINK: &[&str] = &[
    "examples/blink/next.xum",
    "-P",
    "CLK_HZ=18",
    "-P",
    "BLINK_HZ=3",
    "--sim",
];
const SHORT: &str = "examples/blink/short.jsonl";
const EVENTS: &[&str] = &["examples/clocks/high.xum", "--events"];

fn command(args: &[&str]) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.env_clear().args(args);
    cmd
}

fn pipe(args: &[&str], rows: &str) -> Output {
    let mut child = command(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(rows.as_bytes())
        .unwrap();
    child.wait_with_output().unwrap()
}

#[test]
fn batching_is_explicit_and_requires_a_positive_decimal_size_in_replay_mode() {
    for options in [
        &["--batch-size", "2"][..],
        &["--session", "--batch-size", "2"],
        &["--emit", "sv", "--batch-size", "2"],
        &["--sim", "-", "--batch-size"],
        &["--sim", "-", "--batch-size", "2", "--batch-size", "2"],
        &["--sim", "-", "--batch-size", "0"],
        &["--sim", "-", "--batch-size", "18446744073709551616"],
        &["--sim", "-", "--batch-size", "-1"],
        &["--sim", "-", "--batch-size", "+2"],
        &["--sim", "-", "--batch-size", "1.5"],
    ] {
        let out = command(&[BLINK[0]]).args(options).output().unwrap();
        assert_eq!(out.status.code(), Some(1), "{options:?} {out:?}");
        assert!(out.stdout.is_empty());
        let error = String::from_utf8(out.stderr).unwrap();
        assert!(
            error.contains("--batch-size") || error.contains("--session"),
            "{options:?} {error}"
        );
    }
}

#[test]
fn file_replay_matches_unbatched_including_reset_partial_tail_and_completion() {
    for (args, file, count) in [
        (BLINK, SHORT, 5),
        (
            &["examples/clocks/level.xum", "--events"][..],
            "examples/clocks/level.jsonl",
            59,
        ),
    ] {
        let reference = command(args).arg(file).output().unwrap();
        assert!(reference.status.success() && reference.stderr.is_empty());
        assert_eq!(reference.stdout.lines().count(), count + 1);
        for size in ["1", "2", "4", "5", "256"] {
            let out = command(&["--batch-size", size])
                .args(args)
                .arg(file)
                .output()
                .unwrap();
            assert_eq!(out, reference, "{file}, batch {size}");
        }
    }
}

#[test]
fn reset_at_or_across_a_boundary_does_not_restart_sample_numbers() {
    let mut rows = std::fs::read_to_string(SHORT)
        .unwrap()
        .trim_end()
        .to_owned();
    rows.push_str(
        r#"
{"inputs":{"rst":0},"before":{"led":0},"expect":{"led":0}}
{"inputs":{"rst":0},"before":{"led":0},"expect":{"led":0}}
{"inputs":{"rst":0},"before":{"led":0},"expect":{"led":1}}"#,
    );
    let reference = pipe(&[BLINK, &["-"]].concat(), &rows);
    assert!(reference.status.success() && reference.stderr.is_empty());
    let completion = reference.stdout.lines().last().unwrap().unwrap();
    assert_eq!(
        serde_json::from_str::<Value>(&completion).unwrap(),
        json!({"engine":"interpreter","status":"ok","samples":8,"checked":8})
    );
    for size in ["4", "5", "6"] {
        let args = [BLINK, &["-", "--batch-size", size]].concat();
        assert_eq!(pipe(&args, &rows), reference, "batch {size}");
    }
}

#[test]
fn failed_rows_keep_only_the_successful_prefix_on_either_side_of_boundaries() {
    // Reset every time so the expected LED value is independent of position.
    let valid = "{\"inputs\":{\"rst\":1},\"expect\":{\"led\":0}}\n";
    let plain = [BLINK, &["-"]].concat();
    let batched = [BLINK, &["-", "--batch-size", "4"]].concat();
    let success = pipe(&plain, &valid.repeat(10));
    assert!(success.status.success());
    for index in [1, 3, 4, 5, 7, 8, 9] {
        let before = valid.repeat(index - 1);
        let prefix = success
            .stdout
            .split_inclusive(|&b| b == b'\n')
            .take(index - 1)
            .flatten()
            .copied()
            .collect::<Vec<_>>();
        for (bad, code) in [
            (r#"{"inputs":{"rst":1},"expect":{"led":1}}"#, "E_MISMATCH"),
            ("{", "E_VECTOR"),
        ] {
            let input = format!("{before}{bad}\n{valid}BAD\n");
            let out = pipe(&batched, &input);
            assert_eq!(out, pipe(&plain, &input), "row {index} {code}");
            assert_eq!(out.status.code(), Some(1));
            assert_eq!(out.stdout, prefix);
            let error = String::from_utf8(out.stderr).unwrap();
            assert!(
                error.contains(&format!("{code}: sample {index}")),
                "{error}"
            );
        }
    }
}

// Keep stdin open until the response is visible. A timeout must also reap the
// child if a future buffered writer starts waiting for EOF or another batch.
fn interact(
    args: &[&str],
    size: usize,
    input: &[Value],
    expected: &[Value],
    bad: Value,
    error: &str,
) {
    let mut cmd = command(args);
    cmd.arg("-");
    if size != 0 {
        cmd.arg("--batch-size").arg(size.to_string());
    }
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut stdin = child.stdin.take().unwrap();
    let mut stdout = BufReader::new(child.stdout.take().unwrap()).lines();
    let batch = size.max(1);
    assert_eq!(input.len(), expected.len());
    let out = thread::scope(|scope| {
        let (tx, rx) = mpsc::channel();
        scope.spawn(move || {
            for (rows, replies) in input.chunks(batch).zip(expected.chunks(batch)) {
                for row in rows {
                    writeln!(stdin, "{row}").unwrap();
                }
                // A partial final batch must become visible on failure, even
                // when the producer has not closed its end of the pipe.
                if rows.len() < batch {
                    writeln!(stdin, "{bad}").unwrap();
                }
                for want in replies {
                    let line = stdout.next().unwrap().unwrap();
                    assert_eq!(serde_json::from_str::<Value>(&line).unwrap(), *want);
                }
            }
            if input.len().is_multiple_of(batch) {
                writeln!(stdin, "{bad}").unwrap();
            }
            assert!(stdout.next().is_none());
            let _ = tx.send(());
        });
        let result = rx.recv_timeout(Duration::from_secs(5));
        if result.is_err() {
            let _ = child.kill();
        }
        let output = child.wait_with_output().unwrap();
        assert!(result.is_ok(), "missing reply {result:?}: {output:?}");
        output
    });
    assert_eq!(out.status.code(), Some(1));
    let text = String::from_utf8(out.stderr).unwrap();
    assert!(text.contains(error), "{text}");
}

#[test]
fn live_pipes_report_each_boundary_and_fail_without_waiting_for_eof() {
    for size in [0, 1, 2, 3] {
        interact(
            BLINK,
            size,
            &[json!({"inputs":{"rst":1}}), json!({"inputs":{"rst":0}})],
            &[
                json!({"sample":1,"before":null,"after":{"led":0}}),
                json!({"sample":2,"before":{"led":0},"after":{"led":0}}),
            ],
            json!({"inputs":{"rst":1},"before":{"led":1}}),
            "E_MISMATCH: sample 3 phase=before signal=led expected=1 actual=0",
        );
        interact(
            EVENTS,
            size,
            &[
                json!({"inputs":{"gate":0,"d":1},"expect":{"q":null}}),
                json!({"inputs":{"gate":1,"d":1}}),
            ],
            &[
                json!({"event":1,"after":{"q":null}}),
                json!({"event":2,"after":{"q":1}}),
            ],
            json!({"inputs":{"gate":0,"d":0},"expect":{"q":null}}),
            "E_MISMATCH: event 3 signal=q expected=null actual=1",
        );
    }
}
