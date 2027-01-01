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

/// Enumerate independent early/late choices at absolute pin times. Read the
/// physical fixture, not the producer's clock arrivals, graph or layout.
fn margins(byte: u8, name: &str) -> Option<[i64; 6]> {
    if byte & 0x0f != 0x0f {
        return None;
    }
    let device: toml::Value = toml::from_str(DEVICE).unwrap();
    let corner = &device["scenarios"]["corners"][name];
    let cells = &corner["cells"];
    let switches = &corner["switches"];
    let register = &cells["store"];
    let pair = |v: &toml::Value| [v[0].as_integer().unwrap(), v[1].as_integer().unwrap()];
    let pad = pair(&cells["reference"]["comb"]["PAD"]["pulse"]);
    let rise = pair(&switches["tree"]);
    let fall = if let Some(edges) = corner.get("clock_edges") {
        let edge = &edges[0];
        assert_eq!(edge["switch"].as_str(), Some("tree"));
        assert_eq!(edge["rising"].as_bool(), Some(false));
        let set = byte & (1 << edge["bit"].as_integer().unwrap()) != 0;
        if set == edge["value"].as_bool().unwrap() {
            pair(&edge["delay_ps"])
        } else {
            rise
        }
    } else {
        rise
    };
    let receive = pair(&cells["receive"]["comb"]["PAD"]["drive"]);
    let transmit = pair(&cells["transmit"]["comb"]["sense"]["PAD"]);
    let entry = pair(&switches["entry"]);
    let exit = pair(&switches["exit"]);
    let tcq = pair(&register["tcq"]["state"]);
    let setup = register["setup"]["CLK"].as_integer().unwrap();
    let hold = register["hold"]["CLK"].as_integer().unwrap();
    let [high, low] = pair(&register["pulse"]["trigger"]);
    let mut worst = [i64::MAX; 6];
    for state in 0usize..1 << 13 {
        let choose = |range: [i64; 2], bit: usize| range[(state >> bit) & 1];
        let first = choose(pad, 0) + choose(rise, 1);
        let falling = 5000 + choose(pad, 2) + choose(fall, 3);
        let next = 10000 + choose(pad, 4) + choose(rise, 5);
        let d = choose([50, 100], 6) + choose(receive, 7) + choose(entry, 8);
        let q = first
            + choose(tcq, 9)
            + choose(exit, 10)
            + choose(transmit, 11)
            + choose([-25, 100], 12);
        let observed = [
            next - setup - d,
            d - first - hold,
            5000 - q,
            q - (-5000),
            falling - first - high,
            next - falling - low,
        ];
        for (minimum, value) in worst.iter_mut().zip(observed) {
            *minimum = (*minimum).min(value);
        }
    }
    Some(worst)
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
        let measured = margins(bytes[0], corner).unwrap();
        assert_eq!(measured, expected, "independent STA for {corner}");
        let rows = scenarios["corners"][corner]["checks"].as_array().unwrap();
        assert_eq!(rows.len(), 6);
        for ((endpoint, kind), margin) in identities.into_iter().zip(measured) {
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

#[test]
fn alternate_clock_must_reach_a_separate_mux_input_in_the_published_image() {
    let dir = std::env::temp_dir().join(format!("xumi-clock-spare-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::create_dir(dir.join("fabric")).unwrap();
    let device = dir.join("fabric/device.toml");
    fs::write(dir.join("one.xum"), DESIGN).unwrap();
    let mut board: Value = serde_json::from_str(PINS).unwrap();
    board["clock_plan"]["references_hz"]["4"] = serde_json::json!(100000000);
    board["clock_plan"]["events"]["unit"]
        .as_array_mut()
        .unwrap()
        .push(serde_json::json!({
            "at_ps":20000,"source":"4","present":true,"enable":true,"reset":false,
            "acquired":true,"expect_locked":true,"expect_valid":true
        }));
    fs::write(dir.join("pins.json"), board.to_string()).unwrap();
    let mut data = DEVICE
        .replace(r#""stored"]"#, r#""stored","spare","mux_b"]"#)
        .replace(r#""output", "state"]"#, r#""output", "state","spare_pad"]"#)
        .replace("bits = 8", "bits = 8\npools = {selector = 2}")
        .replace(
            "writes = [{bit = 0, value = true}]",
            "writes = [{bit = 0, value = true}, {bit = 4, value = true}]\nclaims = {selector = 1}",
        )
        .replace(
            r#"banks = {"1" = "west"}"#,
            r#"banks = {"1" = "west", "4" = "west"}"#,
        )
        .replace(r#"sources = ["1"]"#, r#"sources = ["1","4"]"#)
        .replace("dynamic = false", "dynamic = true")
        .replace("switches = {tree =", "switches = {backup = [1, 2], tree =");
    data.push_str(
        r#"
[scenarios.network.controllers.unit.inputs."4"]
site = "auxiliary"
terminal = "mux_b"
switches = ["backup"]

[[sites]]
name = "auxiliary"
mode = "reference"
x = 0
y = 2
resources = ["spare_pad"]
pad = "4"
pins = {pulse = "spare"}

[[switches]]
name = "backup"
from = "spare"
to = "mux_b"
writes = [{bit = 4, value = true}]
claims = {selector = 1}
"#,
    );
    data.push_str(
        r#"
[channels.input_route]
region = "east"
capacity = 2
wires = ["spare", "mux_b"]
"#,
    );
    for (bad, why) in [
        (
            data.replace(", {bit = 4, value = true}", ""),
            "not present in the image",
        ),
        (
            data.replace("selector = 2", "selector = 1"),
            "exceeds capacity",
        ),
        (
            data.replace(r#"terminal = "mux_b""#, r#"terminal = "stored""#),
            "missing alternate connection",
        ),
    ] {
        fs::write(&device, bad).unwrap();
        let failure = run(&dir, None, "retry");
        let diagnostic = String::from_utf8_lossy(&failure.stderr);
        assert!(
            !failure.status.success() && diagnostic.contains(why),
            "{diagnostic}"
        );
        assert!(!dir.join("retry").exists());
    }
    fs::write(device, data).unwrap();
    let result = run(&dir, Some("timing-2"), "retry");
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert_eq!(fs::read(dir.join("retry/image.bit")).unwrap(), [0x1f]);
    let report: Value =
        serde_json::from_slice(&fs::read(dir.join("retry/report.json")).unwrap()).unwrap();
    let scenarios = &report["timing_analysis"]["scenarios"];
    let winner = report["optimization"]["candidates"]
        .as_array()
        .unwrap()
        .iter()
        .find(|row| row["key"] == report["optimization"]["winner"])
        .unwrap();
    assert_eq!(winner["occupied"]["selector"], 2);
    assert_eq!(winner["channels"]["used"]["input_route"], 2);
    assert_eq!(winner["peak"], "1");
    assert_eq!(scenarios["network"]["occupied"]["selector"], 2);
    assert_eq!(scenarios["network"]["backup_roots"], serde_json::json!([6]));
    let checks = scenarios["corners"]["slow"]["checks"].as_array().unwrap();
    let output = checks
        .iter()
        .find(|r| r["endpoint"] == "q" && r["check"] == "setup")
        .unwrap();
    assert_eq!(output["slack_ps"], "4836");
    fs::remove_dir_all(dir).unwrap();
}
