#![cfg(all(
    feature = "full-product",
    feature = "reset-budgets",
    feature = "pure-functions"
))]

use serde_json::{json, Value};
use std::fmt::Write;
use std::{
    fs,
    path::Path,
    process::{Command, Output},
};
use xumi::fabric::{description::compile, synth::synthesize};

const DEVICE: &str = include_str!("../experiments/stage190/products/chain/device.toml");
const DESIGN: &str = include_str!("../experiments/stage190/products/chain/fft_pair.xum");
const CONTROLLER: &str = include_str!("../experiments/stage190/products/chain/fft_bin.xum");
const PINS: &str = include_str!("../experiments/stage190/products/chain/pins.json");
const TIMING: &str = include_str!("../experiments/stage190/products/chain/fft_pair.xumt");
const PERIOD: &str = "acc.feedback_period_ps = 7000";

#[test]
fn direct_cascade_is_an_ordered_exclusive_word_not_a_routing_preference() {
    for (old, new, why) in [
        (
            r#"c0="bus0",c1="bus1""#,
            r#"c0="bus1",c1="bus0""#,
            "bit order",
        ),
        (r#"cascade = "direct_out""#, "", "bit order"),
        (r#"pins={p="x0"}"#, r#"pins={p="bus0"}"#, "ordinary pin"),
        (
            r#"cascade = "direct_in""#,
            r#"cascade = "direct_out""#,
            "combinational",
        ),
        (r#"priority="clear""#, r#"priority="enable""#, "priority"),
        (r#"edge="rising""#, r#"edge="falling""#, "edge"),
        (PERIOD, "acc.feedback_period_ps = 0", "feedback_period_ps"),
        (
            PERIOD,
            "store.feedback_period_ps = 200",
            "feedback_period_ps",
        ),
    ] {
        let error = compile(&DEVICE.replace(old, new)).unwrap_err();
        assert!(error.contains(why), "{error}");
    }
    let switch = r#"
[[switches]]
name = "bypass"
from = "x1"
to = "bus3"
writes = [{bit=7,value=true}]
"#;
    let error = compile(&format!("{DEVICE}{switch}")).unwrap_err();
    assert!(error.contains("touches direct cascade"), "{error}");
    let clocked = format!("timing_source = \"example\"\n{DEVICE}");
    let arc = |edge: &str| clocked.replace("[modes.acc]", &format!("[modes.acc]\narcs = [{edge}]"));
    let bad = arc(r#"{kind="comb",from="d1",to="p1",delay_ps=100}"#);
    assert!(compile(&bad)
        .unwrap_err()
        .contains("incompatible timing role"));
    let good = arc(
        r#"{kind="setup",from="ce",to="trigger",delay_ps=40},{kind="tcq",from="trigger",to="p1",delay_ps=50}"#,
    );
    let d = compile(&good).unwrap();
    let t = &d.bindings["modes"]["acc"]["timing"];
    assert_eq!(t["setup"]["EN"], 40);
    assert_eq!(t["tcq"]["Q1"], 50);
}

#[test]
fn only_the_original_edge_clear_value_and_hold_can_be_absorbed() {
    let device = compile(DEVICE).unwrap().device;
    let map = |source: &str| {
        let design = xumi::compile("fft_pair.xum", source, &Default::default()).unwrap();
        synthesize(&design, &device)
    };
    for (old, new) in [
        ("reset sync high", "reset async high"),
        ("uint[10] = 0", "uint[10] = 1"),
        ("smul(y", "umul(y"),
        ("update : total", "update : term"),
        ("total +% term", "total -% term"),
        ("en ? update : total", "term"),
    ] {
        assert!(map(&DESIGN.replace(old, new)).is_err(), "accepted {new}");
    }
    let c = map(DESIGN).unwrap();
    let cell = |kind: &str| c.cells.iter().find(|cell| cell.kind == kind).unwrap();
    let source = cell("product:s5xs5+pre+direct_out");
    let sink = cell("clocked_product:s5xs5+pre+post+feedback+direct_in");
    assert_eq!(sink.name, "total");
    assert!(!c
        .cells
        .iter()
        .any(|c| matches!(c.kind.as_str(), "dff" | "lut")));
    for i in 0..10 {
        assert_eq!(
            source.outputs[&format!("Q{i}")],
            sink.inputs[&format!("C{i}")]
        );
    }
    for (port, pin) in [("clk", "CLK"), ("rst", "CLEAR"), ("en", "EN")] {
        let driver = c.cells.iter().find(|c| c.name == port).unwrap();
        assert_eq!(driver.outputs["O"], sink.inputs[pin]);
    }
}

fn implement(root: &Path, out: &str, profile: &str, accumulate: bool) -> Output {
    Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(root)
        .args([
            "implement",
            "fft_pair.xum",
            "--timing",
            "fft_pair.xumt",
            "--pins",
            "pins.json",
            "--device-data",
            "part",
            "--out",
            out,
            "--opt",
            profile,
            "-P",
            if accumulate {
                "ACCUMULATE=true"
            } else {
                "ACCUMULATE=false"
            },
        ])
        .output()
        .unwrap()
}

// Decode the physical byte without using the mapper, its layout or its mode
// signatures. Wires from the board and across the cascade are fixed.
fn edge(image: u8, old: i32, reset: bool, enable: bool, input: [i32; 6]) -> i32 {
    let word = |v: i32, signed| {
        let bits = v & 31;
        if signed && bits >= 16 {
            bits - 32
        } else {
            bits
        }
    };
    assert_ne!(image & 16, 0, "disconnected registered output");
    if reset && (enable || image & 64 != 0) {
        return 0;
    }
    if !enable {
        return old;
    }
    let product = |a, d, k| {
        let pair = if image & 4 != 0 { a + d } else { a };
        word(pair, image & 1 != 0) * word(k, image & 2 != 0)
    };
    let [x, dx, k, y, dy, w] = input;
    let lead = if image & 8 != 0 { product(x, dx, k) } else { 0 };
    let previous = if image & 32 != 0 { old } else { 0 };
    (previous + lead + product(y, dy, w)) & 1023
}

fn controls(image: u8) -> [i32; 4] {
    let input = [-7, 1, -2, 3, 4, 2];
    let first = edge(image, 0, false, true, input);
    let pause = edge(image, first, false, false, [12; 6]);
    let second = edge(image, pause, false, true, input);
    [
        first,
        pause,
        second,
        edge(image, second, true, false, input),
    ]
}

// Radix-2 decimation in frequency, reusing two pre-adders per edge.
// The reference instead takes individual samples and rounds the trig
// coefficients of the direct DFT, with no butterfly or feedback state.
fn fft_vectors(image: u8) -> String {
    let mut vectors = String::new();
    let mut q = None;
    for frame in [
        [-8, 1, 4, 7, 3, -2, -5, 0],
        [0, 0, 0, 0, 0, 7, 0, 0],
        [-8; 8],
    ] {
        let samples = frame
            .iter()
            .rev()
            .fold(0u32, |acc, &sample| (acc << 4) | (sample as u32 & 15));
        for bin in 0usize..8 {
            for (imag, coefficients) in [
                (false, [8, 6, 0, -6, -8, -6, 0, 6]),
                (true, [0, -6, -8, -6, 0, 6, 8, 6]),
            ] {
                let sign = if bin & 1 == 0 { 1 } else { -1 };
                let pair = |i: usize| [frame[i], sign * frame[i + 4], coefficients[(bin * i) % 8]];
                let reference = |n: usize| {
                    let phase = std::f64::consts::FRAC_PI_4 * (bin * n) as f64;
                    let weight = if imag { -phase.sin() } else { phase.cos() };
                    frame[n] * (weight * 8.0).round() as i32
                };
                let half = [0, 1, 4, 5].into_iter().map(reference).sum::<i32>() & 1023;
                let full = (0..8).map(reference).sum::<i32>() & 1023;
                for (reset, enable, index, expected) in [
                    (true, false, 0, 0),
                    (false, true, 0, half),
                    (false, false, 2, half),
                    (false, true, 2, full),
                ] {
                    let [x, dx, k] = pair(index);
                    let [y, dy, w] = pair(index + 1);
                    let next = edge(image, q.unwrap_or(0), reset, enable, [x, dx, k, y, dy, w]);
                    assert_eq!(
                        next, expected,
                        "frame {frame:?} bin {bin} imag {imag} row {index}"
                    );
                    let ports = [x, dx, k, y, dy, w]
                        .into_iter()
                        .fold(0, |a, b| (a << 5) | (b & 31));
                    let mut row = json!({"inputs":{
                        "rst":u8::from(reset), "en":u8::from(enable),
                        "frame":samples, "bin":bin, "imag":u8::from(imag), "row":index/2},
                        "expect":{"q":expected,"operands":ports}});
                    if let Some(previous) = q {
                        row["before"] = json!({"q":previous,"operands":ports});
                    }
                    writeln!(&mut vectors, "{row}").unwrap();
                    q = Some(next);
                }
            }
        }
    }
    vectors
}

fn successful(result: Output) -> Value {
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    serde_json::from_slice(&result.stdout).unwrap()
}

#[test]
fn all_profiles_preserve_fft_results_and_reject_missing_feedback_timing() {
    let root = std::env::temp_dir().join(format!("xumi-fft-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    let device = root.join("part/device.toml");
    fs::write(&device, DEVICE).unwrap();
    fs::write(root.join("fft_pair.xum"), DESIGN).unwrap();
    fs::write(root.join("fft_bin.xum"), CONTROLLER).unwrap();
    fs::write(root.join("fft_pair.xumt"), TIMING).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    for goal in ["area", "balanced", "timing"] {
        for level in 1..=3 {
            let label = format!("{goal}-{level}");
            let report = successful(implement(&root, &label, &label, true));
            let scenarios = &report["timing_analysis"]["scenarios"];
            assert_eq!(scenarios["status"], "met");
            let checks = scenarios["corners"]["demo"]["checks"].as_array().unwrap();
            let feedback = checks
                .iter()
                .find(|c| c["check"] == "feedback_period")
                .unwrap();
            assert_eq!(feedback["slack_ps"], "2990");
            let image = fs::read(root.join(label).join("image.bit")).unwrap();
            assert_eq!(image, [0x7f]);
            assert_eq!(controls(image[0]), [26, 26, 52, 0]);
        }
    }
    let byte = fs::read(root.join("balanced-2/image.bit")).unwrap()[0];
    for mask in [1, 2, 4, 8, 32, 64] {
        assert_ne!(
            controls(byte ^ mask),
            [26, 26, 52, 0],
            "undetected bit {mask}"
        );
    }
    fs::write(root.join("vectors.jsonl"), fft_vectors(byte)).unwrap();
    let sim = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(&root)
        .args([
            "fft_bin.xum",
            "--lib",
            "fft_pair.xum",
            "--sim",
            "vectors.jsonl",
        ])
        .output()
        .unwrap();
    assert!(
        sim.status.success(),
        "{}",
        String::from_utf8_lossy(&sim.stderr)
    );

    for replacement in ["", "acc.feedback_period_ps = 9991"] {
        fs::write(&device, DEVICE.replace(PERIOD, replacement)).unwrap();
        let result = implement(&root, "retry", "timing-2", true);
        assert!(!result.status.success());
        assert!(!root.join("retry").exists());
        let message = String::from_utf8_lossy(&result.stderr);
        assert!(message.contains("feedback_period"), "{message}");
    }
    fs::write(&device, DEVICE.replace(PERIOD, "")).unwrap();
    let store = successful(implement(&root, "store", "timing-2", false));
    let checks = store["timing_analysis"]["scenarios"]["corners"]["demo"]["checks"]
        .as_array()
        .unwrap();
    assert!(!checks.iter().any(|c| c["check"] == "feedback_period"));
    let image = fs::read(root.join("store/image.bit")).unwrap();
    assert_eq!(image, [0x5f]);
    assert_eq!(controls(image[0]), [26, 26, 26, 0]);
    fs::write(&device, DEVICE).unwrap();
    successful(implement(&root, "retry", "timing-2", true));
    assert_eq!(fs::read(root.join("retry/image.bit")).unwrap(), [byte]);
    fs::remove_dir_all(root).unwrap();
}
