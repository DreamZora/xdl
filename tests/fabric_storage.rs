//! The byte reader uses only the published wiring and the delivered image.
//! Separate mapping tests check actual gates and physical write pins.
use serde_json::Value;
use std::{collections::BTreeMap, fs, process::Command};
use xumi::{
    fabric::{
        description::compile,
        synth::{alternatives, synthesize},
        Circuit,
    },
    ir::Design,
    project::Project,
};

const DEVICE: &str = include_str!("../experiments/stage190/storage/device.toml");
const PINS: &str = include_str!("../experiments/stage190/storage/examples/pins.json");
const TENSOR: &str = include_str!("../experiments/stage190/storage/examples/tensor.xum");
const DATA: &str = include_str!("../experiments/stage190/storage/examples/weights.hex");

fn replay([a, b, mode]: [u8; 3]) -> Vec<u8> {
    assert_eq!(mode & !9, 6, "both banks must be enabled");
    let mut rows = [0; 4];
    for (address, word) in rows.iter_mut().enumerate() {
        let part = |byte: u8| ((byte >> (7 - address)) & 1) | (((byte >> (3 - address)) & 1) << 1);
        *word = part(a) | (part(b) << 2);
    }
    let mut q = 0;
    let mut trace = rows.to_vec();
    // read enable, read address, write enable, write address, data, mask
    for (re, r, we, w, d, m) in [
        (true, 0, true, 0, 6, 10),
        (true, 0, false, 0, 0, 15),
        (false, 1, true, 1, 5, 15),
        (true, 1, true, 1, 0, 0),
        (true, 3, true, 2, 11, 15),
        (true, 2, false, 3, 0, 15),
    ] {
        let old = rows[r];
        if we {
            rows[w] = (rows[w] & !m) | (d & m);
        }
        if re {
            q = if mode & 1 == 0 { old } else { rows[r] };
        }
        trace.push(q);
    }
    trace
}

#[test]
fn actual_images_preserve_collisions_across_profiles_and_recovery() {
    let root = std::env::temp_dir().join(format!("xumi-banks-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    let run = |output: &str, profile: &str, expected: Option<[u8; 3]>| {
        let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&root)
            .env_clear()
            .args([
                "implement",
                "tensor.xum",
                "--image",
                "DATA=weights.hex",
                "--device-data",
                "part",
                "--pins",
                "pins.json",
                "--opt",
                profile,
                "--out",
                output,
            ])
            .output()
            .unwrap();
        let path = root.join(output);
        let stderr = String::from_utf8_lossy(&result.stderr);
        assert_eq!(
            result.status.success(),
            expected.is_some(),
            "{output}: {stderr}"
        );
        let Some(expected) = expected else {
            assert!(!path.exists());
            return;
        };
        let bytes: [u8; 3] = fs::read(path.join("image.bit"))
            .unwrap()
            .try_into()
            .unwrap();
        assert_eq!(bytes, expected, "{profile}");
        let last = if expected[1] == 0x3d { 15 } else { 7 };
        let collision = if expected[2] == 7 { 3 } else { 9 };
        let trace = [9, 10, 4, last, collision, 3, 3, 5, last, 11];
        assert_eq!(replay(bytes), trace);
        for bit in 0..=16 {
            let mut broken = bytes;
            broken[bit / 8] ^= 1 << (bit % 8);
            assert_ne!(replay(broken), trace, "bit {bit}");
        }
        let report: Value = serde_json::from_slice(&result.stdout).unwrap();
        let timing = &report["timing_analysis"]["scenarios"];
        assert_eq!(timing["status"], "met");
        assert_eq!(timing["checks"], 56);
        let rows = timing["corners"]["bench"]["checks"].as_array().unwrap();
        let outputs: Vec<_> = rows
            .iter()
            .filter(|v| v["check"] == "setup" && v["path"]["class"] == "output")
            .collect();
        assert_eq!(outputs.len(), 4);
        for row in outputs {
            assert_eq!(
                row["slack_ps"],
                if bytes[2] & 8 == 0 { "280" } else { "880" }
            );
        }
    };

    let device = root.join("part/device.toml");
    let source = root.join("tensor.xum");
    let image = root.join("weights.hex");
    fs::write(&source, TENSOR).unwrap();
    fs::write(&image, DATA).unwrap();
    fs::write(&device, DEVICE).unwrap();
    let slow = Some([0x95, 0x3c, 6]);
    let fast = Some([0x95, 0x3c, 14]);
    for family in ["area", "balanced", "timing"] {
        for level in 1..=3 {
            let name = format!("{family}-{level}");
            run(&name, &name, if family == "area" { slow } else { fast });
        }
    }
    fs::write(&source, TENSOR.replace("read_old", "read_new")).unwrap();
    run("forward", "area-3", Some([0x95, 0x3c, 7]));
    fs::write(&source, TENSOR).unwrap();
    fs::write(&image, "9\na\n4\nf\n").unwrap();
    run("high", "area-3", Some([0x95, 0x3d, 6]));
    fs::write(&image, DATA).unwrap();
    let missing = DEVICE.replace(",s=3,t=3}", ",s=3}");
    fs::write(&device, missing).unwrap();
    run("retry", "timing-3", None);
    let (head, tail) = DEVICE
        .split_once("[scenarios.corners.bench.cells.quick]")
        .unwrap();
    fs::write(
        &device,
        format!(
            "{head}[scenarios.corners.bench.cells.quick]{}",
            tail.replacen(",s=3,t=3}", ",s=3}", 1)
        ),
    )
    .unwrap();
    run("fallback", "timing-3", slow);
    for (from, to) in [
        ("read_old", "read_new"),
        ("write_active_high = true", "write_active_high = false"),
        ("active_high=true", "active_high=false"),
    ] {
        fs::write(&device, DEVICE.replace(from, to)).unwrap();
        run("retry", "area-3", None);
    }
    fs::write(&device, DEVICE.replace("plain", "unfamiliar")).unwrap();
    run("retry", "area-3", slow);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn device_compiler_binds_named_pins_and_initialization_before_search() {
    for (from, to, error) in [
        ("width = 2", "width = 0", "positive"),
        ("depth = 4", "depth = 5", "expected 3 pins"),
        ("data = [\"u\",\"v\"]", "data = [\"u\"]", "expected 2 pins"),
        ("pins=[\"s\",\"t\"]", "pins=[\"s\"]", "expected 2 pins"),
        (
            "output = [\"x\",\"y\"]",
            "output = [\"x\",\"v\"]",
            "duplicate pin",
        ),
        ("7,3,6,2,5,1,4,0", "7,3,6,2,5,1,4", "expected 8 offsets"),
        ("7,3,6,2,5,1,4,0", "7,3,6,2,5,1,4,7", "duplicate offset"),
        ("7,3,6,2,5,1,4,0", "7,3,6,2,5,1,4,16", "aliased parameter"),
        ("7,3,6,2,5,1,4,0", "7,3,6,2,5,1,4,24", "out of range"),
        (
            "from=\"left\", to=\"commit\"",
            "from=\"left\", to=\"tick\"",
            "timing role",
        ),
        (
            "from=\"tick\", to=\"x\"",
            "from=\"commit\", to=\"x\"",
            "timing role",
        ),
        ("write_active_high = true", "", "write_active_high"),
        (
            "behavior = \"read_old\"",
            "behavior = \"shared_hold\"",
            "shared port",
        ),
        (
            "behavior = \"read_old\"",
            "behavior = \"unknown\"",
            "unknown",
        ),
    ] {
        let msg = compile(&DEVICE.replacen(from, to, 1)).unwrap_err();
        assert!(msg.contains(error), "{from} -> {to}: {msg}");
    }
    let desc = compile(DEVICE).unwrap();
    assert_eq!(desc.device.lut_inputs, 0);
    let mode = &desc.bindings["modes"]["plain"];
    assert_eq!(mode["ports"]["D1"], "v");
    assert_eq!(mode["timing"]["setup"]["W0"], 10);
    assert_eq!(mode["timing"]["tcq"]["Q0"], 650);
    let inverted = compile(&DEVICE.replace("init = {", "init = {invert=true,")).unwrap();
    let bank = inverted
        .device
        .sites
        .iter()
        .find(|s| s.name == "lower_plain")
        .unwrap();
    assert_eq!(bank.params[0], [14]); // bit 7 clears when logical bit 0 is one
}

fn design(source: &str, data: &str) -> Design {
    Project::default()
        .build_with_images(
            &BTreeMap::from([("top.xum".into(), source.into())]),
            "top.xum",
            &Default::default(),
            &[],
            &BTreeMap::from([("DATA".into(), data.into())]),
        )
        .unwrap()
        .simulation_design()
        .unwrap()
}

// Mapping tests need shapes and gates but no placed routes. Keep the
// physical example above separate from this library of additional modes.
const CONTROLS: &str = r#"
[modes.gate]
role = "logic"
inputs = ["s","t"]
output = "q"
nodes = [{name="f", op="table", address=["s","t"], start=0}]
result = "f"

[[sites]]
name = "gate"
mode = "gate"
resources = ["lower"]
x = 0
y = 0
base = 20
pins = {s="r", t="w", q="q0"}

[modes.capture]
role = "register"
clock = "clk"
edge = "rising"
input = "d"
output = "x"

[[sites]]
name = "capture"
mode = "capture"
resources = ["upper"]
x = 1
y = 0
pins = {clk="c", d="d0", x="q0"}
"#;

const SHARED: &str = r#"
[modes.single]
role = "memory"
depth = 4
width = 4
behavior = "shared_hold"
ports = {type="shared", clock="beat", enable="open", address=["a","b"]}
write_enable = "save"
write_active_high = true
data = ["u","v","w","z"]
output = ["i","j","k","l"]
mask = {active_high=true, pins=["m","n","o","p"]}
init = {start=0}

[[sites]]
name = "whole"
mode = "single"
resources = ["lower","upper"]
x = 1
y = 0
base = 0
pins = {beat="c",open="r",save="w",a="a0",b="a1",u="d0",v="d1",w="d2",z="d3",i="q0",j="q1",k="q2",l="q3",m="m0",n="m1",o="m2",p="m3"}
"#;

#[test]
fn one_port_needs_proof_and_cannot_silently_drop_a_mask() {
    let base = DEVICE.split_once("[modes.plain]").unwrap().0;
    let single = format!("{base}{CONTROLS}{SHARED}");
    let dev = compile(&single).unwrap().device;
    let same = TENSOR.replace("weights(wr,", "weights(rd,");
    let exclusive = same.replace("rd, re)", "rd, re & !we)");
    for (source, reason) in [
        (TENSOR, "identical"),
        (&same, "exclusive"),
        (&exclusive.replace("re & !we", "re | !we"), "exclusive"),
        (&same.replace("read_old", "read_new"), "exclusive"),
        (&same.replace(" init DATA", ""), "uninitialized"),
    ] {
        let design = if source.contains("init DATA") {
            design(source, DATA)
        } else {
            xumi::compile("top.xum", source, &Default::default()).unwrap()
        };
        let msg = synthesize(&design, &dev).unwrap_err();
        assert!(msg.contains(reason), "{msg}");
    }
    let legal = design(&exclusive, DATA);
    let mapped = synthesize(&legal, &dev).unwrap();
    let ram = mapped
        .cells
        .iter()
        .find(|c| c.kind.starts_with("ram_hold_"))
        .unwrap();
    assert_eq!(ram.outputs.len(), 4);
    assert!(ram.inputs.contains_key("M3"));
    let unmasked = single
        .replace(
            "mask = {active_high=true, pins=[\"m\",\"n\",\"o\",\"p\"]}",
            "",
        )
        .replace(",m=\"m0\",n=\"m1\",o=\"m2\",p=\"m3\"", "");
    let dev = compile(&unmasked).unwrap().device;
    assert!(synthesize(&legal, &dev).unwrap_err().contains("mask"));
    let whole = design(&exclusive.replace("we, mask)", "we)"), DATA);
    let mapped = synthesize(&whole, &dev).unwrap();
    let ram = mapped
        .cells
        .iter()
        .find(|c| c.kind.starts_with("ram_hold_"))
        .unwrap();
    assert!(!ram.inputs.contains_key("M0"));
    // Both a single shared port and two slices now match the same contract.
    let dev = compile(&format!("{DEVICE}{CONTROLS}{SHARED}"))
        .unwrap()
        .device;
    let plans = alternatives(&legal, &dev).unwrap();
    for count in [1, 2] {
        assert!(plans.iter().any(|(_, c)| c
            .cells
            .iter()
            .filter(|cell| cell.kind.starts_with("ram_"))
            .count()
            == count));
    }
}

// Read the pins on the mapped RAM, including actual LUTs and transaction
// capture. During the high phase no second sampling edge may be invented.
fn falling_transaction(circuit: &Circuit) {
    let mut signals = vec![0u8; circuit.cells.iter().map(|c| c.outputs.len()).sum()];
    let cells = &circuit.cells;
    let dffs: Vec<_> = cells.iter().filter(|c| c.kind == "dff").collect();
    assert_eq!(dffs.len(), 12); // valid, WE, two addresses, four data and four mask bits
    let banks: Vec<_> = cells
        .iter()
        .filter(|c| c.kind.starts_with("ram_fall_"))
        .collect();
    assert_eq!(banks.len(), 2);
    let mut rows = [9u8, 10, 4, 7];
    for (rise, reset, wr, we, d, mask) in [
        (true, 0, 3, 1, 9, 10),
        (false, 1, 0, 0, 6, 5),
        (true, 1, 3, 1, 0, 15),
    ] {
        for cell in cells {
            match cell.kind.as_str() {
                "clock" => signals[cell.outputs["O"]] = 1,
                "input" => {
                    let name = &cell.name;
                    let value = |word: u8| {
                        (word
                            >> name
                                .split_once('[')
                                .unwrap()
                                .1
                                .trim_end_matches(']')
                                .parse::<usize>()
                                .unwrap())
                            & 1
                    };
                    signals[cell.outputs["O"]] = match name.as_str() {
                        "rst" => reset,
                        "we" => we,
                        "re" => 1,
                        s if s.starts_with("wr[") => value(wr),
                        s if s.starts_with("d[") => value(d),
                        s if s.starts_with("mask[") => value(mask),
                        s if s.starts_with("rd[") => value(3),
                        _ => panic!("unexpected port {name}"),
                    };
                }
                "lut" => {
                    // In a swapped cover the inverter can use I1 alone.
                    let address = cell.inputs.iter().fold(0usize, |a, (pin, &net)| {
                        let i = pin.strip_prefix('I').unwrap().parse::<usize>().unwrap();
                        a | (usize::from(signals[net]) << i)
                    });
                    signals[cell.outputs["O"]] = cell.params[address];
                }
                _ => (),
            }
        }
        if rise {
            let next: Vec<_> = dffs.iter().map(|c| signals[c.inputs["D"]]).collect();
            for (cell, d) in dffs.iter().zip(next) {
                signals[cell.outputs["Q"]] = d;
            }
        }
        for (bank, cell) in banks.iter().enumerate() {
            let bit = |pin: &str| signals[cell.inputs[pin]];
            let pair = |p: &str| bit(&format!("{p}0")) + 2 * bit(&format!("{p}1"));
            assert_eq!(bit("WE"), u8::from(rise && reset == 1)); // active low
            assert_eq!(pair("W"), 3);
            if !rise {
                let written = pair("D");
                let enabled = !pair("N") & 3;
                let shift = 2 * bank;
                assert_eq!(written, (9u8 >> shift) & 3);
                assert_eq!(enabled, 2);
                let word = &mut rows[usize::from(pair("W"))];
                *word = (*word & !(enabled << shift)) | ((written & enabled) << shift);
            }
        }
        assert_eq!(rows[3], if rise && reset == 0 { 7 } else { 13 });
    }
}

#[test]
fn opposite_edge_keeps_the_accepted_transaction_not_the_live_inputs() {
    let source = TENSOR
        .replace("in clk: clock", "in clk: clock, in rst: reset")
        .replace("reset none", "reset sync high(rst)");
    let storage = DEVICE
        .replace("behavior = \"read_new\"", "behavior = \"falling_write\"")
        .replace("write_active_high = true", "write_active_high = false")
        .replace("active_high=true", "active_high=false");
    let dev = compile(&format!("{storage}{CONTROLS}")).unwrap().device;
    let candidates = alternatives(&design(&source, DATA), &dev).unwrap();
    let mut seen = [false; 2];
    for (_, circuit) in candidates {
        if circuit
            .cells
            .iter()
            .any(|c| c.kind.starts_with("ram_fall_"))
        {
            falling_transaction(&circuit);
            seen[1] = true;
        } else {
            assert!(circuit.cells.iter().any(|c| c.kind.starts_with("ram_old_")));
            seen[0] = true;
        }
    }
    assert_eq!(seen, [true, true]);
    let wrong = design(&source.replace("read_old", "read_new"), DATA);
    assert!(synthesize(&wrong, &dev).unwrap_err().contains("read_new"));
}

#[test]
fn exact_width_slices_keep_signed_payload_and_both_sides_of_the_word_boundary() {
    // Two 33-bit banks. Their ports are independent conductors: this test
    // inspects mapping, not a pad assignment for the larger package.
    let bus = |prefix: &str, n| (0..n).map(|i| format!("{prefix}{i}")).collect::<Vec<_>>();
    let mut wires = bus("in", 66);
    wires.extend(bus("out", 66));
    let prefix = DEVICE
        .split_once("[modes.plain]")
        .unwrap()
        .0
        .replace("bits = 24", "bits = 264")
        .replace("source = [0, 3]", "source = [0, 33]")
        .replace(
            "wires = [",
            &format!("wires = [\"{}\",", wires.join("\",\"")),
        );
    let mut part = format!(
        r#"{prefix}
[modes.chunk]
role = "memory"
depth = 4
width = 33
behavior = "read_old"
ports = {{type="split", read_clock="r", write_clock="w", read_enable="en", read_address=["a","b"], write_address=["x","y"]}}
write_enable = "go"
write_active_high = true
data = {:?}
output = {:?}
init = {{start=0}}
"#,
        bus("d", 33),
        bus("q", 33)
    );
    for (i, region) in ["lower", "upper"].into_iter().enumerate() {
        let mut pins = String::new();
        for j in 0..33 {
            let bit = 33 * i + j;
            pins.push_str(&format!(",d{j}=\"in{bit}\",q{j}=\"out{bit}\""));
        }
        part.push_str(&format!(
            r#"
[[sites]]
name = "{region}"
mode = "chunk"
resources = ["{region}"]
x = 1
y = {i}
base = {}
pins = {{r="c",w="c",en="r",go="w",a="a0",b="a1",x="b0",y="b1"{pins}}}
"#,
            i * 132
        ));
    }
    let device = compile(&part).unwrap().device;
    let source = TENSOR.replace("[4]", "[66]").replace("we, mask)", "we)");
    let words = "20000000000000001\n300000000\n18000000000000000\n0\n";
    let mapped = synthesize(&design(&source, words), &device).unwrap();
    let port = |name: &str| mapped.cells.iter().find(|c| c.name == name).unwrap();
    for (address, set) in [vec![0, 65], vec![32, 33], vec![63, 64], vec![]]
        .iter()
        .enumerate()
    {
        for bit in 0..66 {
            let bank = port(&format!("weights$bank{}", bit / 33));
            let index = bit % 33;
            assert_eq!(
                bank.params[33 * address + index],
                u8::from(set.contains(&bit))
            );
            assert_eq!(
                bank.inputs[&format!("D{index}")],
                port(&format!("d[{bit}]")).outputs["O"]
            );
            assert_eq!(
                bank.outputs[&format!("Q{index}")],
                port(&format!("q[{bit}]")).inputs["I"]
            );
        }
    }
    let too_small = design(&source.replace("[66]", "[65]"), DATA);
    assert!(synthesize(&too_small, &device)
        .unwrap_err()
        .contains("geometry"));
}
