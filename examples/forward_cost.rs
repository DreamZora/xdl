//! Stage 39b. One independent build, image edit, recovery and checked replay.
//! Run via python3 -m experiments.stage39cost in a directory with prepared inputs.
#[allow(dead_code)]
#[path = "profile_replay/common.rs"]
mod common;

use serde_json::json;
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, fs, time::Instant};
use xumi::project::{Build, Project};

fn timed<T>(f: impl FnOnce() -> T) -> (T, u128) {
    let start = Instant::now();
    let result = f();
    (result, start.elapsed().as_nanos())
}

fn digest(text: &str) -> String {
    use std::fmt::Write;
    let mut out = String::with_capacity(64);
    for byte in Sha256::digest(text.as_bytes()) {
        write!(&mut out, "{byte:02x}").unwrap();
    }
    out
}

fn main() {
    let fmt = std::env::args().nth(1).expect("sv or rtlil");
    assert!(matches!(fmt.as_str(), "sv" | "rtlil"));
    let text = fs::read_to_string("Ram.xum").unwrap();
    let image = fs::read_to_string("data.hex").unwrap();
    let rows = common::decode(&fs::read_to_string("checks.jsonl").unwrap()).unwrap();
    let broken = text.replace("drive delayed = sink", "drive delayed = missing");
    assert_ne!(text, broken);
    let inputs = BTreeMap::from([("Ram.xum".into(), text)]);
    let invalid = BTreeMap::from([("Ram.xum".into(), broken)]);
    let images = BTreeMap::from([("DATA".into(), image)]);
    let mut edit = images.clone();
    edit.get_mut("DATA").unwrap().replace_range(0..4, "0000");
    assert_ne!(edit, images);
    let build = |project: &mut Project, sources, data| {
        project.build_with_images(sources, "Ram.xum", &Default::default(), &[], data)
    };
    let emit = |b: &Build| b.rtl(&fmt, true, false).unwrap();
    let mut project = Project::default();
    let (first, build_ns) = timed(|| build(&mut project, &inputs, &images).unwrap());
    let (output, emit_ns) = timed(|| emit(&first));
    let (plan, plan_ns) = timed(|| first.simulation_plan().unwrap());
    let (mut sim, model_ns) = timed(|| plan.interpreter().unwrap());
    let names: Vec<_> = sim.outputs().map(|s| s.name.as_str()).collect();
    let (_, first_ns) = timed(|| {
        let sample = common::replay(&mut sim, &rows[..1], true).unwrap();
        common::check(&rows[..1], &names, &sample).unwrap();
    });
    let mut fresh = plan.interpreter().unwrap();
    let (samples, replay_ns) = timed(|| common::replay(&mut fresh, &rows, true).unwrap());
    common::check(&rows, &names, &samples).unwrap();

    let rebuild = |p: &mut Project, data| emit(&build(p, &inputs, data).unwrap());
    let (hot, reuse_ns) = timed(|| rebuild(&mut project, &images));
    let (changed, edit_ns) = timed(|| rebuild(&mut project, &edit));
    let (restored, restore_ns) = timed(|| rebuild(&mut project, &images));
    let (error, diagnostic_ns) = timed(|| build(&mut project, &invalid, &images).err().unwrap());
    let (recovered, recovery_ns) = timed(|| rebuild(&mut project, &images));
    let cold_error = build(&mut Project::default(), &invalid, &images)
        .err()
        .unwrap();
    assert_eq!(error.code, "E_NAME");
    assert_eq!(format!("{error:?}"), format!("{cold_error:?}"));
    assert_ne!(changed, output);
    assert_eq!(changed, rebuild(&mut Project::default(), &edit));
    for rtl in [hot, restored, recovered] {
        assert_eq!(rtl, output);
    }
    let report = json!({
        "sha256": digest(&output),
        "edit_sha256": digest(&changed),
        "bytes": output.len(), "samples": rows.len(),
        "instructions": sim.instruction_count(), "slots": sim.slot_count(),
        "error": error.code, "line": error.at.line,
        "sv_forward": cfg!(feature="experimental-ram-forwarding"),
        "word_forward": cfg!(feature="experimental-rtlil-forwarding"),
        "profile": cfg!(feature="profile-replay"), "debug": cfg!(debug_assertions),
        "ns": {
            "build": build_ns, "emit": emit_ns, "plan": plan_ns, "model": model_ns,
            "first": first_ns, "replay": replay_ns, "reuse": reuse_ns, "edit": edit_ns,
            "restore": restore_ns, "diagnostic": diagnostic_ns, "recovery": recovery_ns
        }
    });
    println!("{report}");
}
