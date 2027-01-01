//! Public boundary models. The readback oracle only consumes image.bit.
use serde_json::{json, Value};
use std::{fs, path::Path, process::Command};
use xumi::fabric::{description, interface, joint, synth, PinMap};

const DEVICE: &str = include_str!("../experiments/stage190/interfaces/device.toml");
const PACKET: &str = include_str!("../experiments/stage190/interfaces/packet.xum");
const SAMPLE: &str = include_str!("../experiments/stage190/interfaces/sample.xum");
const SHARED: &str = include_str!("../experiments/stage190/interfaces/shared.xum");
const PACKET_PINS: &str = include_str!("../experiments/stage190/interfaces/packet.json");
const SERIAL_PINS: &str = include_str!("../experiments/stage190/interfaces/serial.json");
const MEMORY_PINS: &str = include_str!("../experiments/stage190/interfaces/memory.json");
const NETWORK_PINS: &str = include_str!("../experiments/stage190/interfaces/network.json");
const SHARED_PINS: &str = include_str!("../experiments/stage190/interfaces/shared.json");

#[test]
fn package_rejects_an_open_model_or_an_impossible_path_before_placement() {
    for (old, new, error) in [
        (
            "model = [\"receiver\"]",
            "model = []",
            "missing digital model",
        ),
        (
            "model = [\"sense\"]",
            "model = [\"parallel\"]",
            "fixed digital model",
        ),
        (
            "channels = [\"memory\"]",
            "channels = [\"lane\"]",
            "unoccupied channel",
        ),
        ("DP=\"DN\"", "DP=\"N\"", "overlapping differential"),
        (
            "site=\"strobe\", role=\"clock\", bank=\"east\"",
            "site=\"strobe\", role=\"clock\", bank=\"west\"",
            "not in bank",
        ),
        (
            "site=\"reset\", role=\"reset\"",
            "site=\"reset\", role=\"input\"",
            "wrong role",
        ),
        (
            "{from=\"reset\", to=\"capture\", pin=\"clear\", via=[\"release\"]},",
            "",
            "missing model input capture.clear",
        ),
        (
            "to=\"capture\", pin=\"trigger\"",
            "to=\"capture\", pin=\"CLK\"",
            "wrong role",
        ),
        ("via=[\"spine\"]", "via=[\"local\"]", "disconnected switch"),
        ("via=[\"spine\"]", "via=[]", "unreachable"),
        (
            "from = \"reference\"\nto = \"tick\"\nwrites = [{bit=0",
            "from = \"reference\"\nto = \"tick\"\ninvert = true\nwrites = [{bit=0",
            "inverted path",
        ),
    ] {
        let bad = DEVICE.replacen(old, new, 1);
        assert_ne!(bad, DEVICE);
        let diagnostic = description::compile(&bad).unwrap_err();
        assert!(diagnostic.contains(error), "{old}: {diagnostic}");
    }
    let cycle = DEVICE
        .replace("enable=\"status\"", "enable=\"result\"")
        .replace(
            "from=\"state_pin\", to=\"qualifier\"",
            "from=\"qualifier\", to=\"qualifier\"",
        );
    let error = description::compile(&cycle).unwrap_err();
    assert!(error.contains("combinational cycle"), "{error}");
    description::compile(DEVICE).unwrap();
}

#[test]
fn same_logic_on_an_ordinary_register_or_shortcut_is_not_a_hard_binding() {
    let mut desc = description::compile(DEVICE).unwrap();
    let board: Value = serde_json::from_str(SERIAL_PINS).unwrap();
    let pins: PinMap = serde_json::from_value(board["pins"].clone()).unwrap();
    let requests = serde_json::from_value(board["interfaces"].clone()).unwrap();
    interface::bind(&mut desc.bindings, &pins, requests).unwrap();
    let design = xumi::compile("sample.xum", SAMPLE, &Default::default()).unwrap();
    let device = &desc.device;
    let circuit = synth::synthesize(&design, device).unwrap();
    let proposals = joint::solve(&circuit, device, &desc.graph, &pins, &desc.bindings, 1).unwrap();
    let valid = proposals
        .iter()
        .find(|layout| interface::verify(device, &desc.bindings, &circuit, layout).is_ok())
        .unwrap();
    let mut wrong = valid.clone();
    let ordinary = device
        .sites
        .iter()
        .position(|site| site.name == "ordinary")
        .unwrap();
    let target = wrong
        .sites
        .iter_mut()
        .find(|slot| device.sites[**slot].name == "receiver")
        .unwrap();
    *target = ordinary;
    device
        .configure(&desc.graph, &circuit, &pins, &wrong)
        .unwrap();
    let error = interface::verify(device, &desc.bindings, &circuit, &wrong).unwrap_err();
    assert!(error.contains("receiver"), "{error}");

    let mut wrong = valid.clone();
    let clock = circuit
        .cells
        .iter()
        .find(|cell| cell.kind == "clock")
        .unwrap()
        .outputs["O"];
    // Parallel edges with the same endpoints. The shorter one is not the spine.
    wrong.routes.get_mut(&clock).unwrap()[0].1 = 0;
    device
        .configure(&desc.graph, &circuit, &pins, &wrong)
        .unwrap();
    let error = interface::verify(device, &desc.bindings, &circuit, &wrong).unwrap_err();
    assert!(error.contains("required switch spine"), "{error}");
    interface::verify(device, &desc.bindings, &circuit, valid).unwrap();
}

fn deliver(
    dir: &Path,
    source: &str,
    pins: &str,
    profile: Option<&str>,
    dest: &str,
) -> Result<u16, String> {
    fs::write(dir.join("top.xum"), source).unwrap();
    fs::write(dir.join("pins.json"), pins).unwrap();
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.current_dir(dir).env_clear().args([
        "implement",
        "top.xum",
        "--device-data",
        "device",
        "--pins",
        "pins.json",
        "--out",
        dest,
    ]);
    if let Some(profile) = profile {
        cmd.args(["--opt", profile]);
    }
    let out = cmd.output().unwrap();
    if !out.status.success() {
        assert!(!dir.join(dest).exists());
        return Err(String::from_utf8(out.stderr).unwrap());
    }
    let report: Value =
        serde_json::from_slice(&fs::read(dir.join(dest).join("report.json")).unwrap()).unwrap();
    assert_eq!(report["timing_analysis"]["scenarios"]["status"], "met");
    let requested: Value = serde_json::from_str(pins).unwrap();
    assert_eq!(
        report["device_bindings"]["interface_bindings"]["modes"],
        requested["interfaces"]["modes"]
    );
    let bytes = fs::read(dir.join(dest).join("image.bit")).unwrap();
    Ok(u16::from_le_bytes(bytes.try_into().unwrap()))
}

// An asynchronous pulse between opportunities flushes the two history bits.
// Sample the application output before each edge. The two optional bypasses
// are read independently of the producer's choice of circuit and route.
fn opportunities(word: u16) -> Option<Vec<bool>> {
    if word & 0x020f != 0x020d {
        return None;
    }
    let (mut a, mut b) = (None, None);
    let mut trace = Vec::new();
    for (reset, edge, ready, up) in [
        (true, false, true, true),
        (true, true, true, true),
        (false, true, true, true),
        (false, true, false, true),
        (false, true, true, false),
        (false, true, false, true),
        (false, true, true, true),
        (true, false, false, true),
        (false, true, false, true),
        (false, true, false, true),
    ] {
        if reset {
            a = Some(false);
            b = Some(false);
        }
        let due = if word & 16 != 0 { b? } else { a? };
        trace.push(due && (up || word & 32 == 0));
        if edge && !reset {
            b = a;
            a = Some(ready);
        }
    }
    Some(trace)
}

// A stopped reference and a live strobe (and vice versa) distinguish the
// sample clock. A missing reset or required pad produces no trusted trace.
fn samples(word: u16, channel: u16) -> Option<Vec<bool>> {
    if word & channel == 0 || word & 4 == 0 || (channel == 64 && word & 0x800 == 0) {
        return None;
    }
    let clock = match word & 0x603 {
        0x201 => 0,
        0x402 => 1,
        _ => return None,
    };
    let mut state = None;
    let mut trace = Vec::new();
    for (reset, edges, data) in [
        (true, [false, false], true),
        (false, [true, false], true),
        (false, [false, true], false),
        (false, [true, false], false),
        (false, [false, true], true),
        (true, [false, false], true),
    ] {
        if reset {
            state = Some(false);
        } else if edges[clock] {
            state = Some(data);
        }
        trace.push(state?);
    }
    Some(trace)
}

#[test]
fn bytes_choose_real_paths_lanes_and_latency_under_all_profiles() {
    let dir = std::env::temp_dir().join(format!("xumi-endpoints-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::create_dir(dir.join("device")).unwrap();
    fs::write(dir.join("device/device.toml"), DEVICE).unwrap();
    let expected = vec![
        false, false, false, false, false, false, true, false, false, false,
    ];
    for family in ["area", "balanced", "timing"] {
        for level in 1..=3 {
            let profile = format!("{family}-{level}");
            let word = deliver(&dir, PACKET, PACKET_PINS, Some(&profile), &profile).unwrap();
            assert_eq!(word, 0x023d);
            assert_eq!(opportunities(word).unwrap(), expected);
            assert!(opportunities(word ^ 16).unwrap()[3]);
            assert!(opportunities(word ^ 32).unwrap()[4]);
            assert!(opportunities(word ^ 4).is_none());
        }
    }
    let reference = vec![false, true, true, false, false, false];
    for (target, pins, expected, channel) in [
        ("serial", SERIAL_PINS, 0x0a45, 64),
        ("memory", MEMORY_PINS, 0x0486, 128),
        ("network", NETWORK_PINS, 0x0305, 256),
    ] {
        let word = deliver(&dir, SAMPLE, pins, None, target).unwrap();
        assert_eq!(word, expected);
        let trace = samples(word, channel).unwrap();
        if target == "memory" {
            assert_eq!(trace, [false, false, false, false, true, false]);
        } else {
            assert_eq!(trace, reference);
        }
        assert!(samples(word ^ channel, channel).is_none());
    }
    let shared = deliver(&dir, SHARED, SHARED_PINS, Some("timing-3"), "shared").unwrap();
    assert_eq!(shared, 0x033d);
    assert_eq!(opportunities(shared).unwrap(), expected);
    assert_eq!(samples(shared, 256).unwrap(), reference);
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn board_conflicts_are_atomic_and_recoverable() {
    let dir = std::env::temp_dir().join(format!("xumi-bindings-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::create_dir(dir.join("device")).unwrap();
    let file = dir.join("device/device.toml");
    fs::write(&file, DEVICE).unwrap();
    let rejected = |source: &str, pins: &str, reason: &str| {
        let message = deliver(&dir, source, pins, None, "retry").unwrap_err();
        assert!(message.contains(reason), "{reason}: {message}");
    };
    for (old, new, error) in [
        ("eleven", "absent", "part/package mismatch"),
        ("\"packet\"", "\"stacked\"", "memory die not bonded"),
        (
            "\"packet\"",
            "\"transceiver\"",
            "missing independent digital model",
        ),
        ("\"packet\"", "\"unknown\"", "unknown interface"),
        (
            "\"ready\":\"offered\"",
            "\"ready\":\"linked\"",
            "expected pad",
        ),
        ("\"clear\":\"rst_n\",", "", "expected ports"),
        (
            "\"clear\":\"rst_n\"",
            "\"clear\":\"rst_n\",\"clear\":\"rst_n\"",
            "duplicate pin",
        ),
        (
            "\"modes\":",
            "\"reserved\":[\"CN\"],\"modes\":",
            "differential partner",
        ),
    ] {
        rejected(PACKET, &PACKET_PINS.replace(old, new), error);
    }
    rejected(
        &PACKET.replace("in linked", "in monitor: bit @sys, in linked"),
        &PACKET_PINS.replace("\"linked\":\"S\"", "\"linked\":\"S\",\"monitor\":\"CN\""),
        "differential partner",
    );
    rejected(
        SAMPLE,
        &SERIAL_PINS.replace("\"modes\":", "\"reserved\":[\"N\"],\"modes\":"),
        "differential partner",
    );
    let mut conflict: Value = serde_json::from_str(PACKET_PINS).unwrap();
    conflict["interfaces"]["modes"]["serial"] =
        json!({"reference":"clk","data":"offered","clear":"rst_n","out":"grant"});
    rejected(PACKET, &conflict.to_string(), "channel lane");
    conflict.as_object_mut().unwrap().remove("interfaces");
    rejected(PACKET, &conflict.to_string(), "requires explicit interface");
    fs::write(&file, DEVICE.replacen("shared=true", "shared=false", 1)).unwrap();
    rejected(SHARED, SHARED_PINS, "cannot share pad");
    fs::write(&file, DEVICE).unwrap();
    assert_eq!(
        deliver(&dir, PACKET, PACKET_PINS, None, "retry").unwrap(),
        0x023d
    );
    fs::remove_dir_all(dir).unwrap();
}
