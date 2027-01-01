//! The one-byte contract and independent corner values were fixed in
//! experiments/stage189/README.md before the sample was constructed.
use serde_json::Value;
use std::{
    fs,
    path::Path,
    process::{Command, Output},
};

const DEVICE: &str = include_str!("../experiments/stage189/sample/device.toml");
const DESIGN: &str = include_str!("../experiments/stage189/sample/one.xum");
const PINS: &str = include_str!("../experiments/stage189/sample/pins.json");

fn run(dir: &Path, profile: Option<&str>, dest: &str) -> Output {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.current_dir(dir).env_clear().args([
        "implement",
        "one.xum",
        "--device-data",
        "fabric",
        "--pins",
        "pins.json",
        "--out",
        dest,
    ]);
    if let Some(name) = profile {
        cmd.args(["--opt", name]);
    }
    cmd.output().unwrap()
}

fn replay(byte: u8) -> Vec<Option<bool>> {
    let mut q = None;
    let mut result = Vec::new();
    for (edge, datum) in [(true, true), (false, false), (true, false), (true, true)] {
        if edge && byte & 1 != 0 && byte & 8 != 0 {
            q = if byte & 2 != 0 { Some(datum) } else { None };
        }
        result.push(if byte & 4 != 0 { q } else { None });
    }
    result
}

fn inspect(dir: &Path, dest: &str, output: Output) {
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let bundle = dir.join(dest);
    let bytes = fs::read(bundle.join("image.bit")).unwrap();
    assert_eq!(bytes, [0x0f]);
    let expected = vec![Some(true), Some(true), Some(false), Some(true)];
    assert_eq!(replay(bytes[0]), expected);
    for bit in 0..4 {
        assert_ne!(replay(bytes[0] ^ (1 << bit)), expected);
    }
    let report: Value =
        serde_json::from_slice(&fs::read(bundle.join("report.json")).unwrap()).unwrap();
    let scenarios = &report["timing_analysis"]["scenarios"];
    assert_eq!(scenarios["status"], "met");
    assert_eq!(scenarios["checks"], 12);
    let controller = &scenarios["network"]["controllers"]["unit"];
    assert_eq!(controller["sources"]["1"]["vco_hz"], "1000000000");
    assert_eq!(controller["events"][1]["locked"], true);
    assert_eq!(controller["events"][1]["valid"], false);
    let identities = [
        ("sampled", "setup"),
        ("sampled", "hold"),
        ("q", "setup"),
        ("q", "hold"),
        ("sampled", "pulse_high"),
        ("sampled", "pulse_low"),
    ];
    for (corner, expected) in [
        ("slow", [9869, 38, 4838, 4997, 4982, 4952]),
        ("fast", [9885, 41, 4874, 4985, 4977, 4967]),
    ] {
        let rows = scenarios["corners"][corner]["checks"].as_array().unwrap();
        assert_eq!(rows.len(), 6);
        for ((endpoint, kind), margin) in identities.into_iter().zip(expected) {
            let row = rows
                .iter()
                .find(|r| r["endpoint"] == endpoint && r["check"] == kind)
                .unwrap_or_else(|| panic!("missing {corner}: {endpoint} {kind}: {rows:?}"));
            assert_eq!(
                row["slack_ps"],
                margin.to_string(),
                "{corner}: {endpoint} {kind}"
            );
        }
    }
}

#[test]
fn one_byte_implementation_and_failures_are_checked_without_ideal_clock_fallback() {
    let dir = std::env::temp_dir().join(format!("xumi-clock-sample-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::create_dir(dir.join("fabric")).unwrap();
    let device = dir.join("fabric/device.toml");
    fs::write(dir.join("one.xum"), DESIGN).unwrap();
    fs::write(dir.join("pins.json"), PINS).unwrap();
    fs::write(&device, DEVICE).unwrap();
    inspect(&dir, "plain", run(&dir, None, "plain"));
    fs::write(
        &device,
        DEVICE
            .replace("multiply = 10", "multiply = 5")
            .replace("divide = 10", "divide = 5"),
    )
    .unwrap();
    let violation = run(&dir, None, "retry");
    let error = String::from_utf8_lossy(&violation.stderr);
    assert!(
        !violation.status.success() && error.contains("VCO"),
        "{error}"
    );
    assert!(!dir.join("retry").exists());
    fs::write(&device, DEVICE.replace("store.hold.CLK = 7", "")).unwrap();
    let missing = run(&dir, Some("timing-2"), "retry");
    assert!(!missing.status.success());
    assert!(!dir.join("retry").exists());
    fs::write(&device, DEVICE).unwrap();
    inspect(&dir, "retry", run(&dir, Some("timing-2"), "retry"));
    fs::remove_dir_all(dir).unwrap();
}
