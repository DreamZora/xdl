//! Stage 16. No timing assertions in the ordinary test suite.
use std::{collections::BTreeMap, fs, time::Instant};
use xumi::{project::Project, sim::Values};

fn row(r: u32, we: u32, see: u32) -> Values {
    [("r", r), ("we", we), ("see", see)]
        .into_iter()
        .map(|(k, v)| (k.into(), v.into()))
        .collect()
}

#[test]
fn retries_after_unknown_output_or_control_never_skip_checks() {
    let design = xumi::compile(
        "test",
        "module Retry(in c:clock,in r:bit,in we:bit,in see:bit,out y:uint[8]){
            sync rising(c) reset high(r) {
                ram a:uint[8] depth 1
                ram b:uint[8] depth 1
                port q=read_now(a,0)
                port saved=read_new(b,0,1)
                write a(0,7,we)
                write b(0,3,bit_at(q,0) & we)
                drive y=see ? q : saved
            }
        }",
        &Default::default(),
    )
    .unwrap();
    let mut sim = xumi::sim::Interpreter::new(&design).unwrap();
    assert!(sim.tracks_unknown());
    for (inputs, text) in [
        (row(1, 0, 1), "unknown bits on output y"),
        (row(0, 1, 0), "unknown write enable"),
    ] {
        for _ in 0..2 {
            let error = sim.step(&inputs).unwrap_err();
            assert_eq!(error.code, "E_UNINITIALIZED");
            assert!(error.message.contains(text), "{error:?}");
        }
    }
    // The rejected write to b must not even initialize a.
    assert_eq!(sim.step(&row(0, 0, 1)).unwrap_err().code, "E_UNINITIALIZED");
    assert_eq!(sim.step(&row(1, 0, 0)).unwrap().after["y"], 0u32.into());
}

#[test]
fn identical_pins_still_advance_state_and_sample_both_phases() {
    let files = BTreeMap::from([
        (
            "top".into(),
            "module Pair(in c:clock,in r:bit,in we:bit,in see:bit,out y:uint[8]){
            sync rising(c) reset high(r) {
                inst a=Cell(c=c,r=r,en=we)
                inst b=Cell(c=c,r=r,en=!we)
                drive y=see ? a.q : b.q
            }
        }"
            .into(),
        ),
        (
            "cell".into(),
            "module Cell(in c:clock,in r:bit,in en:bit,out q:uint[8]){
            sync rising(c) reset high(r) {
                ram data:uint[8] depth 1 init DATA
                port now=read_now(data,0)
                write data(0,now +% 1,en)
                drive q=now
            }
        }"
            .into(),
        ),
    ]);
    let images = BTreeMap::from([("DATA".into(), "fe\n".into())]);
    let build = Project::default()
        .build_with_images(&files, "top", &Values::new(), &[], &images)
        .unwrap();
    let plan = build.simulation_plan().unwrap();
    for _ in 0..2 {
        let mut sim = plan.interpreter().unwrap();
        assert!(!sim.tracks_unknown());
        assert_eq!(sim.step(&row(0, 1, 1)).unwrap_err().code, "E_UNINITIALIZED");
        let first = sim.step(&row(1, 1, 1)).unwrap();
        assert!(first.before.is_none());
        assert_eq!(first.after["y"], 254u32.into());
        for (inputs, before, after) in [
            (row(0, 1, 1), 254u32, 255u32),
            (row(0, 1, 1), 255, 0),
            (row(0, 1, 1), 0, 1),
            (row(0, 0, 0), 254, 255),
            (row(0, 0, 0), 255, 0),
            (row(1, 0, 1), 1, 1),
        ] {
            assert_eq!(sim.step(&row(0, 0, 2)).unwrap_err().code, "E_VECTOR");
            let sample = sim.step(&inputs).unwrap();
            assert_eq!(sample.before.unwrap()["y"], before.into());
            assert_eq!(sample.after["y"], after.into());
        }
    }
}

// Reuse the existing checked replay and decode implementation. This probe also
// loads complete images and separates graph expansion from program compilation.
#[allow(dead_code)]
#[path = "../examples/profile_replay/common.rs"]
mod common;

#[test]
#[ignore = "run inside the generated project via experiments.stage16"]
fn probe() {
    let mut sources: BTreeMap<_, _> = fs::read_dir(".")
        .unwrap()
        .map(|entry| entry.unwrap().file_name().into_string().unwrap())
        .filter(|name| name.ends_with(".xum"))
        .map(|name| (name.clone(), fs::read_to_string(name).unwrap()))
        .collect();
    let images = [("CODE", "code.hex"), ("DATA", "data.hex")]
        .into_iter()
        .filter_map(|(key, name)| fs::read_to_string(name).ok().map(|s| (key.into(), s)))
        .collect();
    // Let cargo test --include-ignored exercise the probe itself in the
    // repository root. The measurement driver supplies a separate directory.
    let input = if std::path::Path::new("tests/hierarchy_perf.rs").is_file() {
        sources.insert(
            "Fabric.xum".into(),
            include_str!("../examples/counter/next.xum").into(),
        );
        r#"{"inputs":{"rst":1,"clear":0,"enable":1},"expect":{"value":0}}
{"inputs":{"rst":0,"clear":0,"enable":1},"before":{"value":0},"expect":{"value":1}}"#
            .into()
    } else {
        fs::read_to_string("vectors.jsonl").unwrap()
    };
    let rows = common::decode(&input).unwrap();
    let mut project = Project::default();
    let start = Instant::now();
    let build = project
        .build_with_images(&sources, "Fabric.xum", &Values::new(), &[], &images)
        .unwrap();
    let built = Instant::now();
    let plan = build.simulation_plan().unwrap();
    let expanded = Instant::now();
    let mut sim = plan.interpreter().unwrap();
    let ready = Instant::now();
    let names: Vec<_> = sim.outputs().map(|s| s.name.as_str()).collect();
    let begin = Instant::now();
    let trace = common::replay(&mut sim, &rows, !plan.design().domains.is_empty()).unwrap();
    let end = Instant::now();
    common::check(&rows, &names, &trace).unwrap();
    let design = plan.design();
    let report = serde_json::json!({
        "build_ns": (built-start).as_nanos(),
        "expand_ns": (expanded-built).as_nanos(),
        "program_ns": (ready-expanded).as_nanos(),
        "kernel_ns": (end-begin).as_nanos(),
        "nodes": design.nodes.len(),
        "signals": design.signals.len(),
        "instructions": sim.instruction_count(),
        "slots": sim.slot_count(),
        "track_bits": sim.tracks_unknown(),
        "samples": rows.len(),
        "instrumented": cfg!(feature="profile-replay"),
    });
    #[cfg(feature = "profile-replay")]
    let report = {
        let mut report = report;
        let profile = sim.profile();
        report["settles"] = profile.settles.into();
        report["settle_ns"] = (profile.settle.as_nanos() as u64).into();
        report["commit_ns"] = (profile.commit.as_nanos() as u64).into();
        report
    };
    println!("\n{report}");
}
