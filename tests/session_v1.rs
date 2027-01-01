//! Public JSONL session contract. Each request must complete with stdin still open.
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

const PAIR: &str = "examples/hierarchy/Pair.xum";
const LANE: &str = "examples/hierarchy/Lane.xum";
const COUNTER: &str = "examples/counter/next.xum";
const BOARD: &str = "examples/timing/Pair.xumt";
const WIDE: &str = "examples/timing/wide.xumt";
const BLINK: &str = "examples/blink/next.xum";
const SHORT: &str = "examples/blink/short.jsonl";

fn xumi() -> Command {
    let mut command = Command::new(env!("CARGO_BIN_EXE_xumi"));
    command.env_clear();
    command
}

fn exchange(requests: &[&str], exit: i32) -> Vec<Value> {
    let mut child = xumi()
        .arg("--session-v1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let reader = BufReader::new(child.stdout.take().unwrap());
    thread::scope(|scope| {
        let (tx, rx) = mpsc::channel();
        scope.spawn(move || {
            for line in reader.lines() {
                tx.send(line.unwrap()).unwrap();
            }
        });
        let mut writer = child.stdin.take().unwrap();
        let mut replies = Vec::new();
        for request in requests {
            writeln!(writer, "{request}").unwrap();
            let Ok(line) = rx.recv_timeout(Duration::from_secs(5)) else {
                let _ = child.kill();
                panic!("missing reply to {request}: {:?}", child.wait_with_output());
            };
            let reply: Value = serde_json::from_str(&line).unwrap();
            assert_eq!(reply["version"], 1, "{reply}");
            if reply["ok"] == false {
                for field in ["artifacts", "rebuilt", "reused"] {
                    assert!(reply.get(field).is_none(), "{reply}");
                }
            }
            replies.push(reply);
        }
        drop(writer);
        let out = child.wait_with_output().unwrap();
        assert!(rx.recv().is_err(), "unexpected additional reply");
        assert_eq!(out.status.code(), Some(exit), "{out:?}");
        assert!(out.stderr.is_empty(), "{out:?}");
        replies
    })
}

fn standalone(args: &[&str]) -> String {
    let out = xumi().args(args).output().unwrap();
    assert!(out.status.success() && out.stderr.is_empty(), "{out:?}");
    String::from_utf8(out.stdout).unwrap()
}

fn trace(args: &[&str]) -> Value {
    let lines = standalone(args);
    Value::Array(
        lines
            .lines()
            .map(|s| serde_json::from_str(s).unwrap())
            .collect(),
    )
}

#[test]
fn a_later_netmap_cannot_move_the_first_target_error() {
    // Gates charge output bits at the declaration, word RTLIL charges
    // the expanded constant at its use. Both are over the same budget.
    let source = "module Wide(in x:bit, out q:uint[1048577]) { drive q=0 }";
    let file = std::path::absolute(BLINK).unwrap();
    let request = |emit: &[&str]| {
        json!({
            "version":1,"top":BLINK,"emit":emit,"overlays":{(file.to_str().unwrap()):source}
        })
        .to_string()
    };
    let replies = exchange(
        &[
            &request(&["gates"]),
            &request(&["rtlil"]),
            &request(&["sv", "gates", "netmap"]),
            &request(&["map", "gates", "rtlil", "netmap"]),
            &request(&["netmap", "gates", "sv"]),
            &request(&["sv"]),
        ],
        1,
    );
    let gates = &replies[0]["diagnostic"];
    let words = &replies[1]["diagnostic"];
    assert_eq!(gates["code"], "E_TARGET");
    assert_eq!(words["code"], "E_TARGET");
    assert_ne!(gates["primary"], words["primary"]);
    assert_eq!(replies[2]["diagnostic"], *gates);
    assert_eq!(replies[3]["diagnostic"], *gates);
    assert_eq!(replies[4]["diagnostic"], *words);
    assert_eq!(replies[5]["ok"], true);
}

#[test]
fn session_has_no_implicit_files_or_cli_overrides() {
    for args in [
        &["--session-v1", BLINK][..],
        &[BLINK, "--session-v1"],
        &["--session-v1", "--sim", SHORT],
        &["--session-v1", "--session"],
        &["--session-v1", "--lib", LANE],
    ] {
        let out = xumi().args(args).output().unwrap();
        assert_eq!(out.status.code(), Some(1), "{args:?} {out:?}");
        assert!(out.stdout.is_empty() && !out.stderr.is_empty());
    }
}

#[test]
fn rejects_invalid_json_and_duplicate_fields_then_accepts_exact_wide_integers() {
    let lines = [
        "{",
        "null",
        r#"[1,"examples/blink/next.xum"]"#,
        r#"{"top":"missing"}"#,
        r#"{"version":1}"#,
        r#"{"version":2,"top":"missing"}"#,
        r#"{"version":true,"top":"missing"}"#,
        r#"{"version":1,"version":1,"top":"missing"}"#,
        r#"{"version":1,"top":"missing","top":"missing"}"#,
        r#"{"version":1,"top":"missing","unknown":true}"#,
        r#"{"version":1,"top":""}"#,
        r#"{"version":1,"top":"missing","libs":["missing"]}"#,
        r#"{"version":1,"top":"missing","libs":["a","a"]}"#,
        r#"{"version":1,"top":"missing","timing":["a","a"]}"#,
        r#"{"version":1,"top":"missing","libs":[""]}"#,
        r#"{"version":1,"top":"missing","timing":[""]}"#,
        r#"{"version":1,"top":"missing","sim":""}"#,
        r#"{"version":1,"top":"missing","events":""}"#,
        r#"{"version":1,"top":"missing","sim":null}"#,
        r#"{"version":1,"top":"missing","events":null}"#,
        r#"{"version":1,"top":"missing","sim":"-"}"#,
        r#"{"version":1,"top":"missing","events":"-"}"#,
        r#"{"version":1,"top":"missing","emit":["ir","ir"]}"#,
        r#"{"version":1,"top":"missing","emit":["ir"],"no_source_comments":true}"#,
        r#"{"version":1,"top":"missing","emit":["bad"]}"#,
        r#"{"version":1,"top":"missing","sim":"s","events":"e"}"#,
        r#"{"version":1,"top":"missing","params":{"W":1,"W":2}}"#,
        r#"{"version":1,"top":"missing","params":{"W":-1}}"#,
        r#"{"version":1,"top":"missing","params":{"W":1.5}}"#,
        r#"{"version":1,"top":"missing","params":{"W":[true]}}"#,
        r#"{"version":1,"top":"missing","params":{"W":"8"}}"#,
        r#"{"version":1,"top":"missing","params":{"W":null}}"#,
        r#"{"version":1,"top":"missing","params":null}"#,
        r#"{"version":1,"top":"examples/blink/next.xum","capture":true,"params":{"$serde_json::private::Number":1}}"#,
        r#"{"version":1,"top":"examples/blink/next.xum","params":{"1W":1}}"#,
        r#"{"version":1,"top":"examples/blink/next.xum","params":{"CLK_HZ":1237940039285380274899124224},"emit":["ir"]}"#,
        r#"{"version":1,"top":"examples/blink/next.xum"}"#,
    ];
    let replies = exchange(&lines, 1);
    for (request, reply) in lines.iter().zip(&replies[..lines.len() - 2]) {
        assert_eq!(reply["ok"], false, "{request}: {reply}");
        assert_eq!(
            reply["diagnostic"]["code"], "E_REQUEST",
            "{request}: {reply}"
        );
    }
    let wide = &replies[lines.len() - 2];
    assert_eq!(
        wide["artifacts"]["ir"]["parameters"]["CLK_HZ"].to_string(),
        "1237940039285380274899124224"
    );
    let check = replies.last().unwrap();
    assert_eq!(check["ok"], true);
    assert_eq!(check["artifacts"], json!({}));
    assert!(check.get("trace").is_none());
}

#[test]
fn timing_aliases_are_rejected_and_missing_constraints_keep_their_own_code() {
    let request = |timing: Value| {
        json!({"version":1,"top":PAIR,"libs":[LANE,COUNTER],
        "capture":true,"timing":timing,"emit":["timing"]})
        .to_string()
    };
    let replies = exchange(
        &[
            &request(json!([BOARD, format!("./{BOARD}")])),
            &request(json!(["missing.xumt"])),
            &request(json!([BOARD])),
        ],
        1,
    );
    assert_eq!(replies[0]["diagnostic"]["code"], "E_REQUEST");
    assert_eq!(replies[1]["diagnostic"]["code"], "E_TIMING_FILE");
    assert_eq!(replies[1]["diagnostic"]["primary"]["file"], "missing.xumt");
    assert!(replies.iter().all(|r| r.get("bundle").is_none()));
    assert_eq!(replies[2]["ok"], true);
}

#[test]
fn multi_artifact_snapshot_replaces_inputs_and_preserves_the_call_site_on_failure() {
    let mut request = json!({"version":1,"top":PAIR,"libs":[LANE,COUNTER],
        "timing":[BOARD,WIDE],"emit":["ir","sv","v","timing"],"params":{"W":9}});
    let initial = request.to_string();
    request["params"]["W"] = json!(33);
    let missing = json!({"version":1,"top":PAIR}).to_string();
    let defaults = json!({"version":1,"top":PAIR,"libs":[LANE,COUNTER],
                          "emit":["ir","timing"]})
    .to_string();
    let replies = exchange(
        &[
            &initial,
            &request.to_string(),
            &missing,
            &initial,
            &defaults,
        ],
        1,
    );
    let first = &replies[0];
    assert_eq!(first["rebuilt"].as_array().unwrap().len(), 5);
    for format in ["ir", "sv", "v", "timing"] {
        let text = standalone(&[
            PAIR, "--lib", LANE, "--lib", COUNTER, "--timing", BOARD, "--timing", WIDE, "-P",
            "W=9", "--emit", format,
        ]);
        let expected = match format {
            "sv" | "v" => Value::String(text),
            _ => serde_json::from_str(&text).unwrap(),
        };
        assert_eq!(first["artifacts"][format], expected);
    }
    let d = &replies[1]["diagnostic"];
    assert_eq!(d["code"], "E_CONSTRAINT");
    assert_eq!(d["instance"], "Pair.wide");
    assert_eq!(d["params"]["W"], 66);
    assert_eq!(
        d["primary"],
        json!({"file":LANE,"line":3,"column":3,"end_column":8})
    );
    assert_eq!(
        d["secondary"],
        json!({"file":PAIR,"line":8,"column":14,"end_column":18})
    );
    assert_eq!(replies[2]["diagnostic"]["code"], "E_MODULE");
    assert_eq!(replies[3]["rebuilt"], json!([]));
    assert_eq!(replies[3]["artifacts"], first["artifacts"]);
    let fresh = &replies[4]["artifacts"];
    assert_eq!(fresh["timing"]["unconstrained_clocks"], json!(["clk"]));
    assert_eq!(fresh["ir"]["definitions"]["Pair"]["parameters"]["W"], 8);
    assert!(fresh.get("sv").is_none());
}

#[test]
fn step_replay_starts_at_reset_and_reports_only_the_good_prefix_on_mismatch() {
    let mut request = json!({"version":1,"top":BLINK,"emit":["ir"],"sim":SHORT});
    let bad = request.to_string();
    request["params"] = json!({"CLK_HZ":18,"BLINK_HZ":3});
    let good = request.to_string();
    let events = json!({"version":1,"top":BLINK,"params":request["params"],"events":SHORT});
    let replies = exchange(&[&good, &good, &bad, &good, &events.to_string(), &good], 1);
    let expected = trace(&[BLINK, "-P", "CLK_HZ=18", "-P", "BLINK_HZ=3", "--sim", SHORT]);
    for i in [0, 1, 3, 5] {
        assert_eq!(replies[i]["trace"], expected);
    }
    assert_eq!(replies[0]["plan_reused"], false);
    assert_eq!(replies[1]["plan_reused"], true);
    assert_eq!(
        replies[2]["trace"],
        json!(&expected.as_array().unwrap()[..3])
    );
    let d = &replies[2]["diagnostic"];
    assert_eq!(d["code"], "E_MISMATCH");
    assert_eq!(d["params"], json!({"BLINK_HZ":1,"CLK_HZ":50_000_000}));
    assert_eq!(d["instance"], "Blink");
    assert_eq!(
        d["secondary"],
        json!({"file":SHORT,"line":4,"column":1,"end_column":59})
    );
    assert_eq!(
        d["primary"],
        json!({"file":BLINK,"line":13,"column":21,"end_column":24})
    );
    assert_eq!(
        d["event"],
        json!({"kind":"sample","index":4,"phase":"after","signal":"led",
                                  "inputs":{"rst":0},"expected":1,"actual":0})
    );
    // The same vector file lacks an explicit clock. Changing mode must not
    // reuse the implicit input layout or lose the checked step program.
    assert_eq!(replies[4]["diagnostic"]["code"], "E_VECTOR");
    assert_eq!(
        replies[4]["diagnostic"]["event"],
        json!({"index":1,"kind":"event"})
    );
    assert_eq!(replies[4]["trace"], json!([]));
    assert_eq!(replies[5]["plan_reused"], true);
}

#[test]
fn repeated_explicit_events_preserve_initial_unknowns_and_restart_clock_history() {
    let top = "examples/clocks/level.xum";
    let events = "examples/clocks/level.jsonl";
    let request = json!({"version":1,"top":top,"events":events}).to_string();
    let replies = exchange(&[&request, &request], 0);
    let expected = trace(&[top, "--events", events]);
    assert_eq!(
        expected[0]["after"],
        json!({"held_out":null,"seen_out":null})
    );
    assert_eq!(replies[0]["trace"], expected);
    assert_eq!(replies[1]["trace"], expected);
    assert_eq!(replies[1]["plan_reused"], true);
}

#[cfg(feature = "named-data")]
#[test]
fn edit_history_replays_an_exact_undo_without_restoring_registers_or_artifacts() {
    let root = "experiments/stage147edit";
    let base = json!({
        "version":1, "top":format!("{root}/sample.xum"),
        "libs":[format!("{root}/register.xum"),format!("{root}/lookup.xum")],
        "images":{"CODE":format!("{root}/code.hex")},
        "sim":format!("{root}/rows.jsonl"), "edit_history":true, "emit":["ir","sv"]
    });
    let mut engines = vec!["interpreter"];
    if cfg!(feature = "llvm-orc") {
        engines.push("orc");
    }
    for engine in engines {
        let mut a = base.clone();
        a["engine"] = json!(engine);
        let mut b = a.clone();
        b["images"]["CODE"] = json!(format!("{root}/alternate.hex"));
        b["sim"] = json!(format!("{root}/alternate.jsonl"));
        let mut bad = a.clone();
        bad["params"] = json!({"W":9});
        bad["capture"] = json!(true);
        let mut stream = a.clone();
        stream["stream_trace"] = json!(true);
        let mut legacy = a.clone();
        legacy.as_object_mut().unwrap().remove("edit_history");
        let sequence = [&a, &b, &bad, &stream, &b, &legacy, &b];
        let lines: Vec<_> = sequence.iter().map(ToString::to_string).collect();
        let replies = exchange(&lines.iter().map(String::as_str).collect::<Vec<_>>(), 1);
        let first = &replies[0];
        assert!(first["edit"]["changes"].is_null());
        assert_eq!(first["edit"]["plan"], "compiled");
        assert_eq!(first["trace"][1]["after"]["result"], 2321);
        assert_eq!(replies[1]["trace"][1]["after"]["result"], 3089);
        assert_eq!(replies[1]["edit"]["changes"]["images"], json!(["CODE"]));
        assert_eq!(replies[1]["rebuilt"], json!(["lookup", "sample"]));
        assert_eq!(replies[2]["diagnostic"]["code"], "E_MISMATCH");
        assert_eq!(replies[2]["trace"].as_array().unwrap().len(), 1);
        assert!(replies[2].get("bundle").is_some());
        for (i, expected) in [(3, 0), (4, 1)] {
            let reply = &replies[i];
            assert_eq!(reply["edit"]["plan"], "undo");
            assert_eq!(reply["plan_reused"], true);
            assert_eq!(
                reply["edit"]["inputs"],
                if engine == "orc" { "packed" } else { "fresh" }
            );
            assert_eq!(reply["trace"], replies[expected]["trace"]);
            assert_eq!(reply["artifacts"], replies[expected]["artifacts"]);
        }
        assert!(replies[5].get("edit").is_none());
        assert!(replies[6]["edit"]["changes"].is_null());
        assert!(!replies[6]["plan_reused"].as_bool().unwrap());
    }
}

#[test]
fn history_only_accepts_simulations_and_keeps_clocking_modes_separate() {
    let initial = json!({"version":1,"top":PAIR,"edit_history":true});
    let sim = json!({"version":1,"top":BLINK,"params":{"CLK_HZ":18,"BLINK_HZ":3},
                   "sim":SHORT,"edit_history":true});
    let other = json!({"version":1,"top":"examples/clocks/level.xum",
                     "events":"examples/clocks/level.jsonl","edit_history":true});
    let result = exchange(
        &[
            &initial.to_string(),
            &sim.to_string(),
            &other.to_string(),
            &sim.to_string(),
        ],
        1,
    );
    assert_eq!(result[0]["diagnostic"]["code"], "E_REQUEST");
    assert_eq!(result[2]["edit"]["changes"]["mode"], true);
    assert_eq!(result[2]["edit"]["changes"]["top"], true);
    assert_eq!(result[2]["edit"]["mode"], "events");
    assert_eq!(result[3]["edit"]["plan"], "undo");
    assert_eq!(result[1]["trace"], result[3]["trace"]);
}

#[cfg(feature = "static-generate")]
#[test]
fn bool_parameters_participate_in_validation_and_undo() {
    let request = |flag: Value| {
        json!({"version":1,"top":"experiments/stage158params/count.xum",
            "params":{"INVERT":flag,"N":0},"sim":"experiments/stage158params/d.jsonl",
            "emit":["signature","netmap"],"edit_history":true})
        .to_string()
    };
    let mut lines = vec![
        r#"{"version":1,"top":"missing","params":{"W":true}}"#.to_owned(),
        r#"{"version":1,"top":"examples/adder/next.xum","params":{"W":true}}"#.to_owned(),
    ];
    lines.extend([json!(false), json!(true), json!(1), json!(false)].map(request));
    let replies = exchange(&lines.iter().map(String::as_str).collect::<Vec<_>>(), 1);
    assert_eq!(replies[0]["diagnostic"]["code"], "E_IO");
    assert_eq!(replies[1]["diagnostic"]["code"], "E_PARAM");
    assert_eq!(replies[1]["diagnostic"]["params"]["W"], true);
    assert_eq!(replies[2]["trace"][0]["after"]["q"], 17);
    assert_eq!(replies[3]["trace"][0]["after"]["q"], 238);
    assert_eq!(replies[3]["edit"]["changes"]["params"], json!(["INVERT"]));
    assert_eq!(replies[4]["diagnostic"]["code"], "E_PARAM");
    assert_eq!(replies[4]["diagnostic"]["params"]["INVERT"], 1);
    assert_eq!(replies[5]["edit"]["plan"], "undo");
    assert_eq!(replies[5]["artifacts"], replies[2]["artifacts"]);
    assert_eq!(replies[5]["trace"], replies[2]["trace"]);
}
