//! The opt-in path may reorder JSON fields, never observations or diagnostics.
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::process::{Command, Stdio};

fn exchange(requests: &[Value], status: i32) -> Vec<Value> {
    let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .arg("--session-v1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    for r in requests {
        writeln!(input, "{r}").unwrap();
    }
    drop(input);
    let out = child.wait_with_output().unwrap();
    assert_eq!(out.status.code(), Some(status));
    let text = std::str::from_utf8(&out.stdout).unwrap();
    let lines: Vec<_> = text
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert_eq!(lines.len(), requests.len());
    lines
}

#[test]
fn errors_omit_unstarted_traces_and_preserve_successful_prefixes() {
    let req = json!({"version":1,"top":"examples/clocks/level.xum",
                     "events":"examples/clocks/level.jsonl","emit":["signature"]});
    let mut requests = vec![
        json!({"version":1,"top":"missing.xum","sim":"missing.rows"}),
        json!({"version":1,"top":"examples/blink/next.xum","sim":"examples/blink/short.jsonl"}),
        req.clone(),
        req,
    ];
    let ordinary = exchange(&requests, 1);
    assert!(ordinary[0].get("trace").is_none());
    assert_eq!(ordinary[1]["trace"].as_array().unwrap().len(), 3);
    assert_eq!(ordinary[2]["trace"][0]["after"]["seen_out"], Value::Null);
    for req in &mut requests {
        req["stream_trace"] = json!(true);
    }
    assert_eq!(ordinary, exchange(&requests, 1));
    for invalid in [json!(true), json!(1), json!(null)] {
        let bad = json!({"version":1,"top":"examples/blink/next.xum","stream_trace":invalid});
        assert_eq!(exchange(&[bad], 1)[0]["diagnostic"]["code"], "E_REQUEST");
    }
}

#[test]
fn large_prefix_capture_replays_after_deleting_stimulus() {
    let dir = std::env::temp_dir().join(format!("xumi-prefix-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let rows = dir.join("stim");
    let mut request = json!({"version":1,"top":"examples/blink/next.xum","sim":rows,
                           "capture":true,"stream_trace":true});
    for count in [0usize, 1, 2049] {
        fs::write(
            &rows,
            "{\"inputs\":{\"rst\":1}}\n".repeat(count) + "invalid\n",
        )
        .unwrap();
        for engine in if cfg!(feature = "llvm-orc") {
            &["interpreter", "orc"][..]
        } else {
            &["interpreter"][..]
        } {
            if *engine == "orc" {
                request["engine"] = json!(engine);
            } else {
                request.as_object_mut().unwrap().remove("engine");
            }
            let r = exchange(&[request.clone()], 1).remove(0);
            assert_eq!(r["diagnostic"]["code"], "E_VECTOR");
            assert_eq!(r["trace"].as_array().unwrap().len(), count);
            assert_eq!(r["diagnostic"]["event"]["index"], count + 1);
            let mut legacy = request.clone();
            legacy.as_object_mut().unwrap().remove("stream_trace");
            let orig = exchange(&[legacy], 1).remove(0);
            assert_eq!(orig["trace"], r["trace"]);
            assert_eq!(
                orig["bundle"]["prefix_sha256"],
                r["bundle"]["prefix_sha256"]
            );
            let bundle = dir.join("bundle.json");
            fs::write(&bundle, r["bundle"].to_string()).unwrap();
            let text = fs::read_to_string(&rows).unwrap();
            fs::remove_file(&rows).unwrap();
            let replay = Command::new(env!("CARGO_BIN_EXE_xumi"))
                .env_clear()
                .arg("--replay-bundle")
                .arg(&bundle)
                .output()
                .unwrap();
            assert!(replay.status.success(), "{replay:?}");
            fs::write(&rows, text).unwrap();
        }
    }
    fs::write(&rows, "").unwrap();
    let empty = exchange(&[request], 1).remove(0);
    assert_eq!(empty["trace"], json!([]));
    fs::remove_dir_all(dir).unwrap();
}
