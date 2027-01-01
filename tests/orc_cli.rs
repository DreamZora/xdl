//! Engine selection, ORC batching and request boundaries through the public CLI.
use serde_json::{json, Value};
use std::io::{BufRead, Write};
use std::process::{Command, Stdio};

const BLINK: &str = "examples/blink/next.xum";
const SHORT: &str = "examples/blink/short.jsonl";
const DEMO: &[&str] = &[BLINK, "-P", "CLK_HZ=18", "-P", "BLINK_HZ=3", "--sim", SHORT];

fn xumi(args: &[&str]) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.env_clear().args(args);
    cmd
}

fn session(requests: &[&Value]) -> Vec<Value> {
    let mut child = xumi(&["--session-v1"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut pipe = child.stdin.take().unwrap();
    for req in requests {
        writeln!(pipe, "{req}").unwrap();
    }
    drop(pipe);
    let out = child.wait_with_output().unwrap();
    let replies: Vec<Value> = out
        .stdout
        .lines()
        .map(|s| serde_json::from_str(&s.unwrap()).unwrap())
        .collect();
    assert_eq!(replies.len(), requests.len(), "{out:?}");
    let failed = replies.iter().any(|r| r["ok"] == false);
    assert_eq!(out.status.code(), Some(i32::from(failed)), "{replies:?}");
    assert!(out.stderr.is_empty(), "{out:?}");
    replies
}

#[test]
fn interpreter_is_the_default_and_selection_requires_one_valid_engine_and_vectors() {
    let default = xumi(DEMO).output().unwrap();
    assert!(default.status.success(), "{default:?}");
    assert_eq!(
        xumi(DEMO)
            .args(["--engine", "interpreter"])
            .output()
            .unwrap(),
        default
    );
    for (base, extra) in [
        (DEMO, &["--engine"][..]),
        (DEMO, &["--engine", "auto"]),
        (DEMO, &["--engine", "interpreter", "--engine", "orc"]),
        (&[BLINK], &["--engine", "interpreter"]),
    ] {
        let out = xumi(base).args(extra).output().unwrap();
        assert_eq!(out.status.code(), Some(1), "{extra:?}");
        assert!(out.stdout.is_empty());
        assert!(
            String::from_utf8_lossy(&out.stderr).contains("engine"),
            "{out:?}"
        );
    }
    let replies = session(&[
        &json!({"version":1,"top":BLINK,"engine":"interpreter"}),
        &json!({"version":1,"top":BLINK,"sim":SHORT,"engine":"auto"}),
        &json!({"version":1,"top":BLINK,"sim":SHORT,"engine":null}),
    ]);
    for r in replies {
        assert_eq!(r["diagnostic"]["code"], "E_REQUEST", "{r}");
    }
}

#[test]
fn a_combinational_reference_clock_does_not_create_edges() {
    let engine = if cfg!(feature = "llvm-orc") {
        "orc"
    } else {
        "interpreter"
    };
    let out = xumi(&[
        "experiments/stage185/hardware/lanes/lanes.xum",
        "--sim",
        "experiments/stage185/project/truth.jsonl",
        "--engine",
        engine,
    ])
    .output()
    .unwrap();
    assert!(out.status.success(), "{out:?}");
    let mut rows = out
        .stdout
        .lines()
        .map(|line| serde_json::from_str::<Value>(&line.unwrap()).unwrap());
    for (i, q) in [0, 1, 1, 0].into_iter().enumerate() {
        assert_eq!(
            rows.next().unwrap(),
            json!({"sample":i+1,"before":null,"after":{"q":q}})
        );
    }
    assert_eq!(
        rows.next().unwrap(),
        json!({"engine":engine,"status":"ok","samples":4,"checked":4})
    );
    assert!(rows.next().is_none());
}

#[test]
fn unsupported_orc_requests_fail_instead_of_running_another_engine() {
    let top = "examples/clocks/level.xum";
    let events = "examples/clocks/level.jsonl";
    let reject = |args: &[&str], request: Value| {
        let out = xumi(args).args(["--engine", "orc"]).output().unwrap();
        assert_eq!(out.status.code(), Some(1), "{out:?}");
        assert!(out.stdout.is_empty());
        assert!(
            String::from_utf8_lossy(&out.stderr).contains("E_TARGET"),
            "{out:?}"
        );
        let reply = &session(&[&request])[0];
        assert_eq!(reply["diagnostic"]["code"], "E_TARGET", "{reply}");
    };
    reject(
        &[top, "--sim", events],
        json!({"version":1,"top":top,"sim":events,"engine":"orc"}),
    );
    let request = json!({"version":1,"top":top,"events":events,"engine":"orc"});
    #[cfg(not(feature = "llvm-orc"))]
    reject(&[top, "--events", events], request);
    #[cfg(feature = "llvm-orc")]
    {
        let cli = xumi(&[top, "--events", events, "--engine", "orc"])
            .output()
            .unwrap();
        assert!(cli.status.success(), "{cli:?}");
        let trace = cli
            .stdout
            .lines()
            .map(|s| serde_json::from_str::<Value>(&s.unwrap()).unwrap())
            .collect::<Vec<_>>();
        assert_eq!(
            trace.last().unwrap(),
            &json!({"engine":"orc","events":59,"checked":59,"status":"ok"})
        );
        for (i, reply) in session(&[&request, &request]).iter().enumerate() {
            assert_eq!(reply["plan_reused"], i == 1);
            assert_eq!(reply["trace"], json!(trace));
        }
    }
    #[cfg(not(feature = "llvm-orc"))]
    reject(
        DEMO,
        json!({"version":1,"top":BLINK,"sim":SHORT,"engine":"orc"}),
    );
}

#[cfg(feature = "llvm-orc")]
mod native {
    use super::*;
    use std::{fs, io::BufReader, sync::mpsc, thread, time::Duration};

    #[test]
    fn a_129_bit_carry_survives_cli_and_session_recovery() {
        let top = "examples/adder/next.xum";
        let path = std::env::temp_dir().join(format!("xumi-carry-{}.jsonl", std::process::id()));
        let row = json!({"inputs":{"a":u128::MAX,"b":0,"cin":1},"expect":{"sum_out":0,"carry":1}});
        fs::write(&path, row.to_string()).unwrap();
        let out = xumi(&[top, "-P", "W=128", "--engine", "orc", "--events"])
            .arg(&path)
            .output()
            .unwrap();
        let req = json!({"version":1,"top":top,"params":{"W":128},"events":path,"engine":"orc"});
        let mut narrow = req.clone();
        narrow["params"]["W"] = json!(127);
        let replies = session(&[&req, &narrow, &req]);
        fs::remove_file(path).unwrap();
        assert!(out.status.success(), "{out:?}");
        let trace: Vec<Value> = out
            .stdout
            .lines()
            .map(|line| serde_json::from_str(&line.unwrap()).unwrap())
            .collect();
        assert_eq!(
            json!(trace),
            json!([
                {"event":1,"after":{"sum_out":0,"carry":1}},
                {"engine":"orc","events":1,"checked":1,"status":"ok"}
            ])
        );
        assert_eq!(replies[0]["trace"], json!(trace));
        assert_eq!(replies[1]["diagnostic"]["code"], "E_VECTOR");
        assert_eq!(replies[1]["diagnostic"]["event"]["index"], 1);
        assert_eq!(replies[2]["trace"], json!(trace));
    }

    #[test]
    fn stdin_answers_one_sample_at_a_time_with_the_pipe_open() {
        interact("-");
        // A piped descriptor opened as a path must not trigger file read-ahead.
        #[cfg(target_os = "linux")]
        interact("/dev/stdin");
    }

    fn interact(path: &str) {
        let mut child = xumi(&[BLINK, "--engine", "orc", "--sim", path])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let mut input = child.stdin.take().unwrap();
        let reader = BufReader::new(child.stdout.take().unwrap());
        thread::scope(|scope| {
            let (tx, rx) = mpsc::channel();
            scope.spawn(move || {
                for line in reader.lines() {
                    tx.send(serde_json::from_str::<Value>(&line.unwrap()).unwrap())
                        .unwrap();
                }
            });
            for (rst, expected) in [
                (1, json!({"sample":1,"before":null,"after":{"led":0}})),
                (0, json!({"sample":2,"before":{"led":0},"after":{"led":0}})),
            ] {
                writeln!(input, "{}", json!({"inputs":{"rst":rst}})).unwrap();
                let Ok(reply) = rx.recv_timeout(Duration::from_secs(5)) else {
                    let _ = child.kill();
                    panic!("missing reply via {path}: {:?}", child.wait_with_output());
                };
                assert_eq!(reply, expected);
            }
            drop(input);
            let out = child.wait_with_output().unwrap();
            assert!(out.status.success(), "{out:?}");
            assert_eq!(
                rx.recv().unwrap(),
                json!({"engine":"orc","samples":2,"checked":0,"status":"ok"})
            );
            assert!(rx.recv().is_err());
        });
    }

    #[test]
    fn crossing_chunks_keeps_the_first_error_and_only_the_successful_prefix() {
        let path = std::env::temp_dir().join(format!("xumi-orc-{}.jsonl", std::process::id()));
        // At the 1024th edge the old count is 1022, then 1023. At the next
        // edge both phases are visible, including the transition at wrap.
        let mut rows = String::from("{\"inputs\":{\"rst\":1,\"enable\":0,\"clear\":0}}\n");
        rows += &"{\"inputs\":{\"rst\":0,\"enable\":1,\"clear\":0}}\n".repeat(1023);
        rows += r#"{"inputs":{"rst":0,"enable":1,"clear":0},"before":{"value":1023},"expect":{"value":0}}
"#;
        let mismatch = r#"{"inputs":{"rst":0,"enable":1,"clear":0},"before":{"value":1},"expect":{"value":1}}"#;
        // A later invalid row may be seen while filling the JIT input buffer.
        // Only surface that error if all earlier rows match.
        for bad in [
            "{",
            r#"{"inputs":{"rst":1}}"#,
            r#"{"inputs":{},"expect":{"bad":2}}"#,
        ] {
            for (suffix, diagnostic) in [
                (
                    format!("{mismatch}\n{bad}"),
                    "E_MISMATCH: sample 1026 phase=before signal=value expected=1 actual=0",
                ),
                (bad.to_owned(), "E_VECTOR: sample 1026"),
            ] {
                fs::write(&path, format!("{rows}{suffix}\n")).unwrap();
                let run = |engine| {
                    xumi(&["examples/counter/next.xum", "-P", "W=10", "--sim"])
                        .arg(&path)
                        .args(["--batch-size", "256", "--engine", engine])
                        .output()
                        .unwrap()
                };
                let out = run("orc");
                let reference = run("interpreter");
                assert_eq!(out.status.code(), Some(1));
                assert_eq!(out.stdout.lines().count(), 1025);
                let err = String::from_utf8(out.stderr).unwrap();
                assert!(err.contains(diagnostic), "{err}");
                assert_eq!(err, String::from_utf8(reference.stderr).unwrap());
                assert!(
                    out.stdout == reference.stdout,
                    "different prefix for {suffix}"
                );
            }
        }
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn sessions_reuse_code_but_reset_state_and_preserve_the_engine_in_replay_bundles() {
        let mut req = json!({"version":1,"top":BLINK,"sim":SHORT,"engine":"interpreter",
                             "params":{"CLK_HZ":18,"BLINK_HZ":3}});
        let reference = req.clone();
        req["engine"] = json!("orc");
        let failure = json!({"version":1,"top":BLINK,"sim":SHORT,"engine":"orc","capture":true});
        let dir = std::env::temp_dir().join(format!("xumi-orc-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let stimulus = dir.join("no-reset.jsonl");
        fs::write(&stimulus, r#"{"inputs":{"rst":0}}"#).unwrap();
        let mut missing = req.clone();
        missing["sim"] = json!(stimulus);
        let replies = session(&[&reference, &req, &missing, &req, &failure]);
        fs::remove_file(stimulus).unwrap();
        assert_eq!(replies[1]["plan_reused"], false);
        assert_eq!(replies[2]["diagnostic"]["code"], "E_UNINITIALIZED");
        assert_eq!(replies[2]["diagnostic"]["event"]["index"], 1);
        assert_eq!(replies[2]["trace"], json!([]));
        assert_eq!(replies[3]["plan_reused"], true);
        let mut trace = replies[0]["trace"].clone();
        assert_eq!(trace[5]["engine"], "interpreter");
        trace[5]["engine"] = json!("orc");
        assert_eq!(replies[1]["trace"], trace);
        assert_eq!(replies[3]["trace"], trace);
        assert_eq!(replies[4]["trace"], json!(&trace.as_array().unwrap()[..3]));
        let bundle = &replies[4]["bundle"];
        assert_eq!(bundle["request"], failure);
        assert_eq!(bundle["diagnostic"]["code"], "E_MISMATCH");
        assert_eq!(bundle["diagnostic"]["event"]["index"], 4);
        fs::write(dir.join("bundle.json"), bundle.to_string()).unwrap();
        let out = xumi(&["--replay-bundle", "bundle.json"])
            .current_dir(&dir)
            .output()
            .unwrap();
        fs::remove_dir_all(dir).unwrap();
        assert!(out.status.success() && out.stderr.is_empty(), "{out:?}");
        let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(reply["reproduced"], true);
        assert_eq!(reply["diagnostic"], bundle["diagnostic"]);
    }
}
