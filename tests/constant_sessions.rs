//! A user function can replace a legacy call but never a prefixed constant.
//! Edit only its file in a live project and compare with fresh CLI processes.
#![cfg(feature = "native")]

use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::process::{Command, Stdio};

const TOP: &str = "experiments/constant_math/session/top.xdl";
const TAG: &str = "experiments/constant_math/session/tag.xdl";
const TEXT: &str = include_str!("../experiments/constant_math/session/tag.xdl");
const MASK: &str = "std$bits$$mask_merge$W$8";
const FUNCTIONS: &str = "fn bits(x:uint[8]) -> uint[8] { return x +% 1 }
    fn exact_div(x:uint[8], y:uint[8]) -> uint[8] { return x +% y }
    ";

fn request(engine: &str, n: u32, edit: &str) -> Value {
    json!({
        "version":1, "top":TOP, "libs":[TAG], "library_roots":["stdlib"],
        "params":{"N":n}, "overlays":{(std::path::absolute(TAG).unwrap().to_str().unwrap()):edit},
        "sim":"experiments/constant_math/session/inputs.jsonl", "engine":engine,
        "emit":["source-graph","signature","ir","v","sv","rtlil","gates","map","netmap"]
    })
}

fn session(requests: &[Value]) -> Vec<Value> {
    let mut child = Command::new(env!("CARGO_BIN_EXE_xdl"))
        .env_clear()
        .arg("--session-v1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();
    let mut results = Vec::new();
    for request in requests {
        writeln!(child.stdin.as_mut().unwrap(), "{request}").unwrap();
        let line = lines.next().expect("missing V1 response").unwrap();
        results.push(serde_json::from_str::<Value>(&line).unwrap());
    }
    drop(child.stdin.take());
    assert!(lines.next().is_none());
    let failed = results.iter().any(|r| r["ok"] == false);
    assert_eq!(child.wait().unwrap().code(), Some(i32::from(failed)));
    results
}

fn token<'a>(text: &'a str, span: &Value) -> &'a str {
    let offset = |key: &str| span[key].as_u64().unwrap() as usize - 1;
    let line = text.lines().nth(offset("line")).unwrap();
    &line[offset("column")..offset("end_column")]
}

fn success(reply: &Value, engine: &str, text: &str, mask: u8, tag: [u8; 3]) {
    assert_eq!(reply["ok"], true, "{}", reply["diagnostic"]);
    for (i, data) in [0u8, 5, 255].into_iter().enumerate() {
        let tagged = u32::from_be_bytes([data & mask, tag[0], tag[1], tag[2]]);
        assert_eq!(
            reply["trace"][i],
            json!({
                "sample": i+1, "before":null, "after":{"tagged":tagged}
            })
        );
    }
    assert_eq!(
        reply["trace"][3],
        json!({
            "engine":engine,"samples":3,"checked":0,"status":"ok"
        })
    );

    let a = &reply["artifacts"];
    let edge = &a["source-graph"]["bindings"][0];
    assert_eq!(edge["key"], "std.bits");
    assert_eq!(edge["local"], "bits");
    assert_eq!(edge["path"], "stdlib/std/bits.xdl");
    let name = a["map"]["paths"]["top.labels"].as_str().unwrap();
    let def = &a["map"]["definitions"][name];
    assert_eq!(def["source"], TAG);
    assert_eq!(def["parameters"]["P"], mask + 1);
    for (wire, spelling) in [("fixed", "$bits"), ("plain", "bits"), ("pair", "exact_div")] {
        let signal = &def["signals"][wire];
        assert_eq!(token(text, &signal["drivers"]["bind"]["source"]), spelling);
        for rtl in ["v", "sv"] {
            assert_eq!(token(a[rtl].as_str().unwrap(), &signal[rtl]), wire);
        }
    }
}

fn edits(engine: &str) {
    let user = TEXT.replace("let fixed", &format!("{FUNCTIONS}let fixed"));
    let bad_call = user.replace("fn bits", "const T = bits(P)\n    fn bits");
    let bad_div = user.replace("$bits(P)", "P / 3");
    let bad_input = user.replace("$bits(P)", "$ceil_div(data, 2)");
    let base = request(engine, 13, TEXT);
    let mut unbound = base.clone();
    unbound["library_roots"] = json!([]);
    let edited = request(engine, 13, &user);
    let requests = [
        base.clone(),
        base.clone(),
        edited.clone(),
        request(engine, 13, &bad_call),
        request(engine, 13, &bad_div),
        request(engine, 13, &bad_input),
        unbound,
        edited,
        request(engine, 29, &user),
        request(engine, 29, TEXT),
        base,
    ];
    let replies = session(&requests);

    for (i, (req, hot)) in requests.iter().zip(&replies).enumerate() {
        let cold = session(std::slice::from_ref(req)).pop().unwrap();
        for key in ["version", "ok", "diagnostic", "artifacts", "trace"] {
            assert!(hot[key] == cold[key], "{engine} request {i}: {key} differs");
        }
    }

    for (i, src, code, word) in [
        (3, &bad_call, "E_CONST", "bits"),
        (4, &bad_div, "E_DIV", "/"),
        (5, &bad_input, "E_CONST", "data"),
    ] {
        let reply = &replies[i];
        let diag = &reply["diagnostic"];
        assert_eq!(diag["code"], code, "{diag}");
        assert_eq!(diag["primary"]["file"], TAG);
        assert_eq!(token(src, &diag["primary"]), word);
        assert_eq!(diag["instance"], "top.labels");
        assert_eq!(diag["params"]["P"], 4);
        assert!(reply.get("artifacts").is_none() && reply.get("trace").is_none());
    }
    assert_eq!(replies[6]["diagnostic"]["code"], "E_IMPORT");

    for (i, source, mask, tag) in [
        (0, TEXT, 3, [3, 3, 2]),
        (1, TEXT, 3, [3, 3, 2]),
        (2, &user, 3, [3, 5, 6]),
        (7, &user, 3, [3, 5, 6]),
        (8, &user, 7, [4, 9, 10]),
        (9, TEXT, 7, [4, 4, 4]),
        (10, TEXT, 3, [3, 3, 2]),
    ] {
        let reply = &replies[i];
        success(reply, engine, source, mask, tag);
        let unchanged = matches!(i, 1 | 7);
        assert_eq!(reply["plan_reused"], unchanged, "{engine} request {i}");
        if unchanged {
            assert_eq!(reply["rebuilt"], json!([]));
        } else if i != 0 {
            assert_eq!(reply["reused"], json!([MASK]));
            assert_eq!(
                reply["rebuilt"],
                json!([format!("tag$P${}", mask + 1), "top"])
            );
        }
    }
    assert!(replies[0]["artifacts"] == replies[10]["artifacts"]);
    assert!(replies[2]["artifacts"] == replies[7]["artifacts"]);
}

#[test]
fn interpreter_resolves_names_and_recovers_the_last_good_plan() {
    edits("interpreter");
}

#[cfg(feature = "llvm-orc")]
#[test]
fn orc_resolves_names_and_recovers_the_last_good_plan() {
    edits("orc");
}
