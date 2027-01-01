//! A policy change must reach the delivered configuration, not just the report.
use serde_json::Value;
use std::{fs, path::Path, process::Command};

fn implement(root: &Path, case: &str, opt: &str, expected: &[u8]) -> Value {
    let input = Path::new("experiments/stage185/hardware").join(case);
    let output = root.join(format!("{case}-{opt}"));
    let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("implement")
        .arg(input.join(format!("{case}.xum")))
        .arg("--device-data")
        .arg(&input)
        .arg("--pins")
        .arg(input.join("pins.json"))
        .args(["--opt", opt, "--out"])
        .arg(&output)
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{case} {opt}: {}",
        String::from_utf8_lossy(&result.stderr)
    );
    let reply: Value = serde_json::from_slice(&result.stdout).unwrap();
    let report: Value =
        serde_json::from_slice(&fs::read(output.join("report.json")).unwrap()).unwrap();
    assert_eq!(reply, report);
    assert_eq!(reply["optimization"]["opt"], opt);
    assert_eq!(reply["optimization"]["source"], "cli");
    assert_eq!(
        fs::read(output.join("image.bit")).unwrap(),
        expected,
        "{case} {opt}"
    );
    reply
}

#[test]
fn profiles_choose_different_routed_cells_and_replicate_only_when_worthwhile() {
    let root = std::env::temp_dir().join(format!("xumi-profiles-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    // The byte offset is physical, not ordered by either area or delay.
    for (opt, index) in [
        ("area-3", 1),
        ("area-2", 8),
        ("area-1", 5),
        ("balanced-1", 3),
        ("balanced-2", 6),
        ("balanced-3", 0),
        ("timing-1", 2),
        ("timing-2", 7),
        ("timing-3", 4),
    ] {
        let mut image = [0; 9];
        image[index] = 0x6e;
        let reply = implement(&root, "lanes", opt, &image);
        let choices = reply["optimization"]["candidates"].as_array().unwrap();
        assert_eq!(choices.len(), 9, "{opt}");
        assert_eq!(reply["resources"]["lut"], 1);
    }
    let shared = implement(&root, "fanout", "balanced-1", &[0x4f, 0, 0]);
    let copies = implement(&root, "fanout", "balanced-2", &[0, 0x4e, 0x4d]);
    assert_eq!(shared["resources"]["lut"], 1);
    assert_eq!(copies["resources"]["lut"], 2);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn parallel_switch_not_in_the_proposed_tree_cannot_escape_timing() {
    use xumi::fabric::{description, pir::Synthesis, profile::Profile};
    let source = include_str!("../experiments/stage185/hardware/lanes/lanes.xum");
    let part = include_str!("../experiments/stage185/hardware/lanes/device.toml");
    let pins: Value = serde_json::from_str(include_str!(
        "../experiments/stage185/hardware/lanes/pins.json"
    ))
    .unwrap();
    let pins = serde_json::from_value(pins["pins"].clone()).unwrap();
    let top = xumi::compile_with_timing("lanes.xum", source, &Default::default(), &[]).unwrap();
    let view = Synthesis {
        design: &top.design,
        timing: &top.timing,
    };
    let parallel = format!(
        r#"{part}
[[switches]]
name = "implicit"
from = "z4"
to = "q"
writes = [{{bit=38,value=true}}]
"#
    );
    for (data, lane) in [(part, 4), (parallel.as_str(), 7), (part, 4)] {
        let desc = description::compile(data).unwrap();
        let result = view.run(&desc, &pins, 1, Some(Profile::Timing3)).unwrap();
        let mut bytes = [0; 9];
        bytes[lane] = 0x6e;
        assert_eq!(result.image, bytes);
    }
}
