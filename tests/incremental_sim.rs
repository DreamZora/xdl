//! A reused hardware definition need not have compiled execution instructions.
//! Exercise real resident requests, and the public plan API for per-bit masks.
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::io::{BufRead, BufReader, Write};
use std::process::{Command, Stdio};
use xumi::project::Project;
use xumi::sim::Values;

const ROOT: &str = "experiments/stage182";
const ARM: &str = include_str!("../experiments/stage182/arm.xum");
const TOP: &str = include_str!("../experiments/stage182/pair.xum");

fn session(requests: &[&Value], status: i32) -> Vec<Value> {
    let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("--session-v1")
        .env_clear()
        .current_dir(ROOT)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut reader = BufReader::new(child.stdout.take().unwrap());
    let mut replies = Vec::new();
    for request in requests {
        writeln!(child.stdin.as_mut().unwrap(), "{request}").unwrap();
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        replies.push(serde_json::from_str(&line).unwrap());
    }
    assert_eq!(child.wait().unwrap().code(), Some(status));
    replies
}

fn overlay(request: &Value, path: &str, text: &str) -> Value {
    let mut edited = request.clone();
    let path = std::path::absolute(ROOT).unwrap().join(path);
    edited["overlays"] = json!({(path.to_str().unwrap()):text});
    edited
}

fn base() -> Value {
    json!({"version":1, "top":"pair.xum", "libs":["arm.xum","lookup.xum"],
        "images":{"DATA":"data.hex"}, "sim":"rows.jsonl","incremental":true})
}

#[test]
fn link_real_edits_then_restore_without_reusing_registers_or_old_slot_numbers() {
    for engine in ["interpreter", "orc"] {
        if engine == "orc" && !cfg!(feature = "llvm-orc") {
            continue;
        }
        let mut initial = base();
        initial["engine"] = json!(engine);
        let mut subtract = overlay(&initial, "arm.xum", &ARM.replace("+%", "-%"));
        subtract["sim"] = json!("sub.jsonl");
        let mut fault = initial.clone();
        fault["sim"] = json!("fault.jsonl");
        let mut new = initial.clone();
        new["sim"] = json!("new.jsonl");
        let mut image = initial.clone();
        image["images"]["DATA"] = json!("other.hex");
        image["sim"] = json!("other.jsonl");
        let mut events = initial.clone();
        events.as_object_mut().unwrap().remove("sim");
        events["events"] = json!("events.jsonl");
        events["stream_trace"] = json!(true);
        // Inserting data operations before both children changes absolute IDs.
        let shift = overlay(
            &initial,
            "pair.xum",
            &TOP.replace("d=d)", "d=(d +% 1) -% 1)"),
        );
        let sequence = [
            &initial, &new, &shift, &subtract, &fault, &shift, &initial, &image, &initial, &events,
            &events, &initial,
        ];
        let replies = session(&sequence, 1);
        for (i, reply) in replies.iter().enumerate() {
            let mut ordinary = sequence[i].clone();
            ordinary.as_object_mut().unwrap().remove("incremental");
            let cold = session(&[&ordinary], i32::from(i == 4));
            for field in ["trace", "diagnostic", "ok"] {
                assert_eq!(
                    reply[field], cold[0][field],
                    "request {i}, {engine}: {reply}"
                );
            }
            if i == 4 {
                assert_eq!(reply["trace"].as_array().unwrap().len(), 1);
                let event = &reply["diagnostic"]["event"];
                assert_eq!(reply["diagnostic"]["code"], "E_MISMATCH");
                assert_eq!(event["index"], 2);
                assert_eq!(event["phase"], "after");
                assert_eq!(event["actual"], 250);
                continue;
            }
            let detail = &reply["edit"]["fragments"];
            assert_eq!(detail["instances"], json!({"pair":1,"arm":2,"lookup":1}));
            let hit = matches!(i, 1 | 5 | 8 | 10 | 11);
            assert_eq!(reply["plan_reused"], hit, "{i}: {reply}");
            assert_eq!(detail["linked"], !hit);
            assert_eq!(
                detail["jit"],
                match (engine, hit) {
                    ("orc", true) => "reused",
                    ("orc", false) => "compiled",
                    _ => "not_requested",
                }
            );
            let mut compiled: Vec<String> =
                serde_json::from_value(detail["compiled"].clone()).unwrap();
            compiled.sort();
            let expected = match i {
                0 => vec!["arm", "lookup", "pair"],
                2 | 6 => vec!["pair"],
                3 => vec!["arm", "pair"],
                7 => vec!["lookup", "pair"],
                _ => vec![],
            };
            assert_eq!(compiled, expected, "{i}: {reply}");
            assert_eq!(
                detail["reused"].as_array().unwrap().len(),
                3 - compiled.len()
            );
        }
        assert_eq!(
            replies[3]["trace"][3]["after"],
            json!({"a":254,"b":251,"val":160})
        );
        assert_eq!(replies[5]["edit"]["plan"], "undo");
        assert_eq!(replies[7]["edit"]["fragments"]["reason"], "image");
        assert_eq!(replies[7]["edit"]["fragments"]["reused"], json!(["arm"]));
        assert_eq!(replies[9]["edit"]["fragments"]["reason"], "mode");
        assert_eq!(
            replies[9]["trace"][0]["after"],
            json!({"a":null,"b":null,"val":21})
        );
    }
}

#[test]
fn a_checked_but_uncompiled_definition_is_not_a_fragment_hit() {
    let mut plain = base();
    plain.as_object_mut().unwrap().remove("incremental");
    plain["edit_history"] = json!(true);
    let mut invalid = base();
    invalid.as_object_mut().unwrap().remove("sim");
    let shift = overlay(&base(), "pair.xum", &TOP.replace("!pick", "!(!(!pick))"));
    let replies = session(&[&invalid, &plain, &shift], 1);
    assert_eq!(replies[0]["diagnostic"]["code"], "E_REQUEST");
    assert!(replies[1]["edit"].get("fragments").is_none());
    assert_eq!(replies[2]["trace"], replies[1]["trace"]);
    assert_eq!(replies[2]["reused"].as_array().unwrap().len(), 2);
    assert_eq!(replies[2]["edit"]["fragments"]["reused"], json!([]));
    assert_eq!(
        replies[2]["edit"]["fragments"]["compiled"]
            .as_array()
            .unwrap()
            .len(),
        3
    );
}

#[test]
fn simultaneous_collision_does_not_consume_the_edge_or_write_unknown_lanes() {
    let top = "module bus(in w:clock,in r:clock,in x:reset,in y:reset,
        in lanes:uint[8] @push, out q:uint[16] @pop) {
        domain push=rising(w) reset sync high(x)
        domain pop=rising(r) reset sync high(y)
        sync push {
            inst ram0=dual_capture[D=3](wc=w,wrst=x,we=1,wa=0,wd=57,mask=lanes,
                rc=r,rrst=y,re=1,ra=0)
        }
        sync pop { drive q=ram0.q }
    }";
    let mut project = Project::default();
    let mut files = BTreeMap::from([
        ("top".into(), top.into()),
        (
            "child".into(),
            include_str!("../experiments/stage132/dual_capture.xum").to_owned(),
        ),
    ]);
    for data in [57u32, 91] {
        files.insert("top".into(), top.replace("wd=57", &format!("wd={data}")));
        let build = project.build(&files, "top", &Values::new()).unwrap();
        let (plan, stats) = build.incremental_simulation_plan(true).unwrap();
        assert_eq!(stats.compiled.len(), if data == 57 { 2 } else { 1 });
        let check = |mut sim: xumi::sim::EventInterpreter<'_>| {
            let mut edge = |clk: u32, wrst: u32, rrst: u32, mask: u32| {
                sim.event_bits(&Values::from([
                    ("w".into(), clk.into()),
                    ("r".into(), clk.into()),
                    ("x".into(), wrst.into()),
                    ("y".into(), rrst.into()),
                    ("lanes".into(), mask.into()),
                ]))
            };
            edge(0, 1, 1, 255).unwrap();
            edge(1, 1, 1, 255).unwrap();
            edge(0, 0, 0, 1).unwrap();
            let err = edge(1, 0, 0, 1).unwrap_err();
            assert_eq!(err.code, "E_RAM_COLLISION");
            assert_eq!(err.source.as_deref(), Some("child"));
            assert!(err.message.contains("ram0.pairs"));
            assert_eq!(edge(1, 0, 0, 0).unwrap()["q"].known, 0u32.into());
            edge(0, 0, 1, 255).unwrap();
            assert_eq!(edge(1, 0, 1, 255).unwrap()["q"].known, 65535u32.into());
            edge(0, 1, 0, 255).unwrap();
            let q = edge(1, 1, 0, 255).unwrap();
            assert_eq!(q["q"].known, 255u32.into());
            assert_eq!(q["q"].value, data.into());
        };
        check(plan.event_interpreter().unwrap());
        #[cfg(feature = "llvm-orc")]
        check(plan.orc_events().unwrap());
    }
}

#[test]
fn relink_forward_inputs_while_an_older_runner_is_still_live() {
    let top = "module chain(in c:clock,in r:bit,in x:uint[8],out y:uint[8]) {
        sync rising(c) reset high(r) {
            inst end_stage = arm(clk=c, rst=r, en=1, d=start_stage.q)
            inst start_stage = arm(clk=c, rst=r, en=1, d=x)
            drive y=end_stage.q
        }
    }";
    let mut project = Project::default();
    let mut files = BTreeMap::from([("top".into(), top.into()), ("arm".into(), ARM.to_owned())]);
    let old = project.build(&files, "top", &Values::new()).unwrap();
    let (prior, first) = old.incremental_simulation_plan(false).unwrap();
    assert_eq!(first.compiled.len(), 2);
    let mut before = prior.interpreter().unwrap();
    let row = |rst: u32, x: u32| Values::from([("r".into(), rst.into()), ("x".into(), x.into())]);
    before.step(&row(1, 0)).unwrap();
    before.step(&row(0, 9)).unwrap();
    files.insert("top".into(), top.replace("d=x", "d=x +% 1"));
    let current = project.build(&files, "top", &Values::new()).unwrap();
    let (plan, second) = current.incremental_simulation_plan(false).unwrap();
    assert_eq!(second.reused, ["arm"]);
    let mut after = plan.interpreter().unwrap();
    after.step(&row(1, 0)).unwrap();
    after.step(&row(0, 2)).unwrap();
    for (x, old_value, new_value) in [(4, 9u32, 3u32), (0, 22, 11), (1, 35, 20)] {
        assert_eq!(after.step(&row(0, x)).unwrap().after["y"], new_value.into());
        assert_eq!(
            before.step(&row(0, x)).unwrap().after["y"],
            old_value.into()
        );
    }
}

#[test]
fn changing_the_shared_parameter_compiles_once_and_keeps_the_other_branch() {
    let top = "module paths[STEP:pos=1](in clk:clock, in rst:bit, in d:uint[8],
        out a:uint[8], out b:uint[8], out mark:uint[8]) {
        sync rising(clk) reset high(rst) {
            inst left=TraceLane[STEP=STEP](clk=clk,rst=rst,data=d)
            inst right=TraceLane[STEP=STEP](clk=clk,rst=rst,data=d +% 1)
            inst other=arm(clk=clk,rst=rst,en=1,d=d)
            drive a=left.value drive b=right.value drive mark=other.q
        }
    }";
    let sources = BTreeMap::from([
        ("top".into(), top.into()),
        ("arm".into(), ARM.into()),
        (
            "lane".into(),
            include_str!("../examples/mapping/TraceLane.xum").into(),
        ),
    ]);
    let mut project = Project::default();
    for step in [1u32, 2] {
        let build = project
            .build(
                &sources,
                "top",
                &Values::from([("STEP".into(), step.into())]),
            )
            .unwrap();
        let (plan, stats) = build.incremental_simulation_plan(false).unwrap();
        let key = format!("TraceLane$STEP${step}");
        assert_eq!(stats.instances[&key], 2);
        assert_eq!(stats.compiled.iter().filter(|&k| k == &key).count(), 1);
        if step == 2 {
            assert_eq!(stats.reused, ["arm"]);
        }
        let mut sim = plan.interpreter().unwrap();
        for tick in 0..4u32 {
            let pins = Values::from([
                ("rst".into(), u32::from(tick == 0).into()),
                ("d".into(), 9u32.into()),
            ]);
            let outputs = sim.step(&pins).unwrap().after;
            assert_eq!(outputs["a"], (9 + step * tick).into());
            assert_eq!(outputs["b"], (10 + step * tick).into());
            assert_eq!(outputs["mark"], (9 * tick).into());
        }
    }
}

#[test]
fn replay_metadata_follows_the_actual_plan_including_probe_ports() {
    let source = "module inspect(in c:clock, in r:bit, in d:uint[257], out a:uint[257]) {
        sync rising(c) reset high(r) {
            reg held:uint[257] = 0
            next held = d
            drive a = held
        }
    }";
    let build = Project::default()
        .build(
            &BTreeMap::from([("top".into(), source.into())]),
            "top",
            &Values::new(),
        )
        .unwrap();
    let (plan, first) = build.incremental_simulation_plan(false).unwrap();
    let probed = build
        .probed_simulation_plan(&["inspect.held".into()])
        .unwrap();
    for active in [plan, &probed, plan] {
        let inputs: Vec<_> = active.input_signals().map(|p| p.name.as_str()).collect();
        let outputs: Vec<_> = active.output_signals().map(|p| p.name.as_str()).collect();
        assert_eq!(inputs, ["c", "r", "d"]);
        if std::ptr::eq(active, plan) {
            assert_eq!(outputs, ["a"]);
        } else {
            assert_eq!(outputs, ["a", "inspect.held"]);
        }
    }
    let (_, events) = build.incremental_simulation_plan(true).unwrap();
    let (_, hit) = build.incremental_simulation_plan(false).unwrap();
    assert!(first.linked && events.linked && !hit.linked);
    assert_eq!(events.instances, first.instances);
    assert_eq!(hit.instances, first.instances);
}
