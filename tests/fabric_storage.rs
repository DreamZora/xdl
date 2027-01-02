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

#[test]
fn a_falling_domain_cannot_be_assigned_to_a_rising_read_port() {
    let dev = compile(DEVICE).unwrap().device;
    let input = TENSOR.replace("domain tile = rising", "domain tile = falling");
    let reason = synthesize(&design(&input, DATA), &dev).unwrap_err();
    assert!(reason.contains("requires a rising read edge"), "{reason}");
    synthesize(&design(TENSOR, DATA), &dev).unwrap();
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

#[test]
fn an_unknown_cross_port_read_is_not_a_read_first_or_write_first_guarantee() {
    const MODEL: &str = include_str!("../experiments/stage190/storage/noncolliding/device.toml");
    const SOURCE: &str = include_str!("../experiments/stage190/storage/noncolliding/split.xum");
    const PADS: &str = include_str!("../experiments/stage190/storage/noncolliding/pins.json");
    const IMAGE: &str = include_str!("../experiments/stage190/storage/noncolliding/rows.hex");
    let tmp = std::env::temp_dir().join(format!("xumi-guarded-{}", std::process::id()));
    fs::create_dir(&tmp).unwrap();
    fs::create_dir(tmp.join("part")).unwrap();
    fs::write(tmp.join("part/device.toml"), MODEL).unwrap();
    fs::write(tmp.join("pins.json"), PADS).unwrap();
    fs::write(tmp.join("rows.hex"), IMAGE).unwrap();
    for mode in ["read_old", "read_new"] {
        let good = SOURCE.replace("read_old", mode);
        let out = tmp.join(mode);
        for source in [
            good.replace("!re", "re"),
            good.replace("!re, mask", "re, 0"),
            good,
        ] {
            fs::write(tmp.join("split.xum"), &source).unwrap();
            let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
                .current_dir(&tmp)
                .env_clear()
                .args([
                    "implement",
                    "split.xum",
                    "--device-data",
                    "part",
                    "--image",
                    "DATA=rows.hex",
                    "--pins",
                    "pins.json",
                    "--opt",
                    "area-3",
                    "--out",
                    mode,
                ])
                .output()
                .unwrap();
            let stderr = String::from_utf8_lossy(&result.stderr);
            if !source.contains("!re") {
                assert!(!result.status.success());
                assert!(
                    stderr.contains("cannot exclude same-word collision"),
                    "{stderr}"
                );
                assert!(!out.exists());
                continue;
            }
            assert!(result.status.success(), "{stderr}");
            let report: Value = serde_json::from_slice(&result.stdout).unwrap();
            let timing = &report["timing_analysis"]["scenarios"];
            assert_eq!(timing["checks"], 38);
            for pin in ["RE", "WE"] {
                for check in ["setup", "hold"] {
                    assert!(
                        timing["corners"]["bench"]["checks"]
                            .as_array()
                            .unwrap()
                            .iter()
                            .any(|row| row["pin"] == pin && row["check"] == check),
                        "{pin} {check}"
                    );
                }
            }
            let circuit: Circuit =
                serde_json::from_slice(&fs::read(out.join("circuit.json")).unwrap()).unwrap();
            assert_eq!(circuit.cells.len(), 18);
            let bank = circuit.cells.iter().find(|c| c.name == "rows").unwrap();
            assert_eq!(
                bank.kind,
                "ram_collision_undefined_4x4:we-low:mask-high:read-2"
            );
            let pin = circuit
                .cells
                .iter()
                .find(|c| c.name == "re")
                .unwrap()
                .outputs["O"];
            assert_eq!(bank.inputs["WE"], pin);
            assert_eq!(bank.inputs["RE"], pin);
            let bytes = fs::read(out.join("image.bit")).unwrap();
            assert_eq!(bytes, [0xa9, 0x74, 0x01]);
            let mut contents = u16::from_le_bytes([bytes[0], bytes[1]]);
            let mut q = 0;
            for (re, rd, data, mask, expected) in [
                (true, 0usize, 0u16, 0u16, 1u16),
                (true, 1, 0, 0, 2),
                (true, 2, 0, 0, 2),
                (true, 3, 0, 0, 2),
                (true, 4, 0, 0, 0),
                (true, 5, 0, 0, 1),
                (true, 6, 0, 0, 3),
                (true, 7, 0, 0, 1),
                (false, 0, 8, 10, 1),
                (true, 7, 0, 0, 3),
                (true, 6, 0, 0, 1),
                (false, 0, 0, 0, 1),
                (true, 7, 0, 0, 3),
            ] {
                // Fixed wiring: one pad drives both active-high RE and active-low WE.
                // Every write targets row 3.
                if re {
                    q = (contents >> (2 * rd)) & 3;
                } else {
                    contents = (contents & !(mask << 12)) | ((data & mask) << 12);
                }
                assert_eq!(q, expected);
            }
            assert_eq!(contents, 0xd4a9);
        }
    }
    fs::remove_dir_all(tmp).unwrap();
}

#[test]
fn disjoint_rows_allow_parallel_access_but_a_mask_is_not_an_interlock() {
    let undefined = DEVICE
        .replace("read_old", "collision_undefined")
        .replace("read_new", "collision_undefined");
    let dev = compile(&format!("{undefined}{CONTROLS}")).unwrap().device;
    for mode in ["read_old", "read_new"] {
        let source = TENSOR.replace("read_old", mode);
        for good in [
            source.replace("rd, re)", "rd, re & !we)"),
            source.replace("rd, re)", "rd, re & (rd != wr))"),
            source.replace("d, we, mask", "d, we & (wr != rd), mask"),
            source
                .replace("rd, re)", "1, re)")
                .replace("weights(wr,", "weights(0,"),
        ] {
            let mapped = synthesize(&design(&good, DATA), &dev).unwrap();
            assert_eq!(
                mapped
                    .cells
                    .iter()
                    .filter(|c| c.kind.starts_with("ram_collision_undefined_"))
                    .count(),
                2
            );
        }
        for bad in [
            source.replace("rd, re)", "rd, re | (rd != wr))"),
            source.replace("we, mask)", "we, 0)"),
            source.replace("weights(wr,", "weights(rd,"),
            source.clone(),
        ] {
            let err = synthesize(&design(&bad, DATA), &dev).unwrap_err();
            assert!(err.contains("cannot exclude same-word collision"), "{err}");
        }
    }

    // The old pack keeps its exact signatures. If the quick site loses its
    // guarantee, only the plain site can still serve the original collision.
    let old = compile(DEVICE).unwrap();
    assert_eq!(
        old.bindings["modes"]["plain"]["kind"],
        "ram_old_4x2:we-high:mask-high"
    );
    let (head, tail) = DEVICE.split_once("[modes.quick]").unwrap();
    let mixed = format!(
        "{head}[modes.quick]{}",
        tail.replace("read_old", "collision_undefined")
    );
    let dev = compile(&mixed).unwrap().device;
    let plans = alternatives(&design(TENSOR, DATA), &dev).unwrap();
    assert!(!plans.is_empty());
    for (_, c) in plans {
        assert_eq!(
            c.cells
                .iter()
                .filter(|c| c.kind.starts_with("ram_old_"))
                .count(),
            2
        );
        assert!(c
            .cells
            .iter()
            .all(|c| !c.kind.starts_with("ram_collision_undefined_")));
    }
}

#[test]
fn for_narrow_reads_compare_write_rows_not_lane_bits_or_masked_subwords() {
    let source = include_str!("../experiments/stage190/storage/asymmetric/split.xum");
    let data = include_str!("../experiments/stage190/storage/asymmetric/rows.hex");
    let model = include_str!("../experiments/stage190/storage/asymmetric/device.toml")
        .replace("read_old", "collision_undefined");
    // Use the existing 9 Kbit description with a mapping-only logic library.
    let logic = compile(&format!("{DEVICE}{CONTROLS}")).unwrap().device;
    let mut dev = compile(&model).unwrap().device;
    dev.sites.extend(
        logic
            .sites
            .into_iter()
            .filter(|site| matches!(site.kind.as_str(), "lut" | "dff")),
    );
    for read in ["read_old", "read_new"] {
        let source = source.replace("read_old", read);
        for condition in ["we & !re", "we & (slice(rd, 9, 1) != wr)"] {
            let good = source.replace("we, mask)", &format!("{condition}, mask)"));
            for design_text in [
                good.clone(),
                good.replace("in clk: clock", "in clk: clock, in rst: reset")
                    .replace("reset none", "reset sync high(rst)")
                    .replace("reg lane: bit", "reg lane: bit = 1"),
            ] {
                let c = synthesize(&design(&design_text, data), &dev).unwrap();
                let bank = c.cells.iter().find(|c| c.name == "rows").unwrap();
                assert_eq!(
                    bank.kind,
                    "ram_collision_undefined_512x18:we-high:mask-high:read-9"
                );
                let lane = c.cells.iter().find(|c| c.name == "rd[0]").unwrap();
                assert_eq!(bank.inputs["R0"], lane.outputs["O"]);
            }
        }
        for expression in [
            "we, 0",
            "we & bit_at(rd, 0), 511",
            "we & !bit_at(rd, 0), 261632",
            "we & (slice(rd, 8, 0) != wr), mask",
        ] {
            let bad = source.replace("we, mask)", &format!("{expression})"));
            let err = synthesize(&design(&bad, data), &dev).unwrap_err();
            assert!(err.contains("cannot exclude same-word collision"), "{err}");
        }
    }
}

const MAPPED: &str = "init = {offsets=[7,3,6,2,5,1,4,0]}";
const UNKNOWN: &str = "init = {power_up=\"unknown\"}";

#[test]
fn power_up_is_a_mode_requirement_not_an_implicit_zero_image() {
    use xumi::fabric::pir::Synthesis;
    use xumi::fabric::profile::Profile;

    let raw = DEVICE
        .replace(MAPPED, UNKNOWN)
        .replace("base = 0\n", "")
        .replace("base = 8\n", "")
        .replace("bits = 24", "bits = 8")
        .replace("[0, 3]", "[0, 1]")
        .replace("ones = [16]", "ones = [0]")
        .replace("bit=16", "bit=0")
        .replace("bit=17", "bit=1")
        .replace("bit=18", "bit=2")
        .replace("bit=19", "bit=3");
    for invalid in [
        "",
        "init = {power_up=\"zero\"}",
        "init = {power_up=\"unknown\",start=0}",
        "init = {power_up=\"unknown\",invert=false}",
        "init = {power_up=\"unknown\",offsets=[]}",
        "init = {power_up=\"unknown\",repeat=[0]}",
    ] {
        assert!(
            compile(&raw.replacen(UNKNOWN, invalid, 1)).is_err(),
            "{invalid}"
        );
    }
    assert!(compile(&DEVICE.replace(MAPPED, UNKNOWN))
        .unwrap_err()
        .contains("base without"));
    let old = TENSOR.replace(" init DATA", "");
    let mut board: Value = serde_json::from_str(PINS).unwrap();
    let pins = serde_json::from_value(board["pins"].take()).unwrap();
    let plain = xumi::compile("test.xum", &old, &Default::default()).unwrap();
    let original = compile(DEVICE).unwrap();
    assert!(synthesize(&plain, &original.device)
        .unwrap_err()
        .contains("uninitialized bits"));
    let part = compile(&raw).unwrap();
    let zero = design(TENSOR, "0\n0\n0\n0\n");
    for known in [&zero, &design(TENSOR, DATA)] {
        assert!(synthesize(known, &part.device)
            .unwrap_err()
            .contains("no matching memory"));
    }
    for (behavior, profile, expected) in [
        ("read_old", Profile::Area3, 6),
        ("read_old", Profile::Timing3, 14),
        ("read_new", Profile::Area3, 7),
    ] {
        let top = xumi::compile_with_timing(
            "test.xum",
            &old.replace("read_old", behavior),
            &Default::default(),
            &[],
        )
        .unwrap();
        let view = Synthesis {
            design: &top.design,
            timing: &top.timing,
        };
        let result = view.run(&part, &pins, 1, Some(profile)).unwrap();
        assert_eq!(result.image, [expected]);
        assert_eq!(result.analysis["scenarios"]["checks"], 56);
        let banks: Vec<_> = result
            .circuit
            .cells
            .iter()
            .filter(|cell| cell.kind.starts_with("ram_"))
            .collect();
        assert_eq!(banks.len(), 2);
        assert!(banks
            .iter()
            .all(|b| b.params.is_empty() && b.kind.ends_with(":power-up-unknown")));
    }

    // Reuse the quick mode for unconfigured arrays and the plain mode
    // for preloaded data. All other pins and address widths are identical.
    let (before, quick) = DEVICE.split_once("[modes.quick]").unwrap();
    let (quick, after) = quick.split_once("[modes.forward]").unwrap();
    let mixed = format!(
        "{before}[modes.quick]{}[modes.forward]{after}",
        quick
            .replace(MAPPED, UNKNOWN)
            .replace("base = 0\n", "")
            .replace("base = 8\n", "")
    );
    let dev = compile(&mixed).unwrap().device;
    for (source, count) in [(&zero, 8), (&plain, 0)] {
        let mapped = synthesize(source, &dev).unwrap();
        let banks: Vec<_> = mapped
            .cells
            .iter()
            .filter(|c| c.kind.starts_with("ram_"))
            .collect();
        assert_eq!(banks.len(), 2);
        for bank in banks {
            assert_eq!(bank.params, vec![0; count]);
            assert_eq!(bank.kind.ends_with(":power-up-unknown"), count == 0);
        }
    }
}

mod enabled_port {
    use super::*;
    use xumi::fabric::{
        pir::{Delivery, Synthesis},
        profile::Profile,
    };

    const SOURCE: &str = include_str!("../experiments/stage190/storage/enabled/enabled.xum");
    const MODEL: &str = include_str!("../experiments/stage190/storage/enabled/device.toml");
    const PADS: &str = include_str!("../experiments/stage190/storage/enabled/pins.json");
    const ROWS: &str = include_str!("../experiments/stage190/storage/enabled/rows.hex");

    fn deliver(source: &str, part: &str, opt: Option<Profile>) -> Result<Delivery, String> {
        let desc = compile(part).unwrap();
        let mut board: Value = serde_json::from_str(PADS).unwrap();
        let pins = serde_json::from_value(board["pins"].take()).unwrap();
        Synthesis {
            design: &design(source, ROWS),
            timing: &Default::default(),
        }
        .run(&desc, &pins, 1, opt)
    }

    fn check_direct(result: &Delivery, high: bool) {
        assert_eq!(result.circuit.cells.len(), 49);
        let cell = |name: &str| {
            result
                .circuit
                .cells
                .iter()
                .find(|c| c.name == name)
                .unwrap()
        };
        let ram = cell("rows");
        let level = if high { "high" } else { "low" };
        assert_eq!(ram.kind, format!("ram_hold_512x18:we-{level}:mask-none"));
        assert_eq!(ram.inputs.len(), 30);
        assert_eq!(ram.outputs.len(), 18);
        assert!(result.layout.routes.values().all(Vec::is_empty));
        for (pin, port) in [("CLK", "clk"), ("EN", "en"), ("WE", "we")] {
            assert_eq!(ram.inputs[pin], cell(port).outputs["O"]);
        }
        for (prefix, bus, width) in [("A", "addr", 9), ("D", "data", 18)] {
            for bit in 0..width {
                assert_eq!(
                    ram.inputs[&format!("{prefix}{bit}")],
                    cell(&format!("{bus}[{bit}]")).outputs["O"]
                );
            }
        }
        for bit in 0..18 {
            assert_eq!(
                ram.outputs[&format!("Q{bit}")],
                cell(&format!("value[{bit}]")).inputs["I"]
            );
        }

        // A nine-bit group is serialized MSB first, low group first per word.
        let image = &result.image;
        assert_eq!(image.len(), 1164);
        assert_eq!(image[..6], [0x24, 0x50, 0xed, 0, 0, 4]);
        assert_eq!(image[1158..], [0xaf, 0x32, 0, 0, 0, 0]);
        let mut words = [0u32; 512];
        for (p, byte) in image[6..1158].iter().enumerate() {
            for k in 0..8 {
                let bit = 8 * p + k;
                let logical = 9 * (bit / 9) + 8 - bit % 9;
                words[logical / 18] |= u32::from((byte >> (7 - k)) & 1) << (logical % 18);
            }
        }
        assert_eq!(words[..2], [1, 256]);
        assert!(words[2..510].iter().all(|&w| w == 0));
        assert_eq!(words[510..], [512, 131072]);
        let mut q = None;
        for line in include_str!("../experiments/stage190/storage/enabled/ticks.jsonl").lines() {
            let row: Value = serde_json::from_str(line).unwrap();
            let value = |name: &str| row["inputs"][name].as_u64().unwrap() as u32;
            if value("clk") == 1 && value("en") == 1 {
                let slot = &mut words[value("addr") as usize];
                let direction = if high { value("we") } else { 1 - value("we") };
                if (direction == 1) == high {
                    *slot = value("data");
                } else {
                    q = Some(*slot);
                }
            }
            assert_eq!(serde_json::json!(q), row["expect"]["value"]);
        }
    }

    #[test]
    fn exclusive_requests_can_use_two_direct_control_wires() {
        let first = deliver(SOURCE, MODEL, None).unwrap();
        check_direct(&first, true);
        let reordered = SOURCE
            .replace("en & !we", "!we & en")
            .replace("en & we", "we & en");
        let reversed = SOURCE
            .replace("port saved =", "let store = we & en\n        port saved =")
            .replace("data, en & we", "data, store")
            .replace("read_old", "read_new");
        for source in [reordered, reversed] {
            let other = deliver(&source, MODEL, None).unwrap();
            check_direct(&other, true);
            assert_eq!(first.image, other.image);
        }
        let low = MODEL.replace("write_active_high = true", "write_active_high = false");
        let inverted = SOURCE
            .replace("addr, en & !we", "addr, en & we")
            .replace("data, en & we", "data, en & !we");
        let opposite = deliver(&inverted, &low, None).unwrap();
        // Same observations after inverting the external direction pin.
        assert_eq!(opposite.image, first.image);
        check_direct(&opposite, false);

        for (source, model, reason) in [
            (
                SOURCE.replace("en & !we", "en"),
                MODEL.to_string(),
                "cannot prove exclusive",
            ),
            (
                SOURCE.replace("data, en & we", "data, bit_at(addr, 0) & we"),
                MODEL.to_string(),
                "no matching table",
            ),
            (SOURCE.to_string(), low, "no matching table"),
            (
                SOURCE.to_string(),
                MODEL.replace("a0=\"a0\"", "a0=\"a1\""),
                "no verified implementation",
            ),
            (
                SOURCE.to_string(),
                MODEL.replace("en=\"en\"", "en=\"we\""),
                "no verified implementation",
            ),
        ] {
            let error = deliver(&source, &model, None).err().unwrap();
            assert!(error.contains(reason), "{error}");
        }
        assert!(deliver(SOURCE, MODEL, Some(Profile::Area3))
            .err()
            .unwrap()
            .contains("no eligible candidate"));
        assert_eq!(deliver(SOURCE, MODEL, None).unwrap().image, first.image);
    }

    #[test]
    fn qualification_is_not_discarded_when_an_effective_request_has_three_inputs() {
        let base = DEVICE.split_once("[modes.plain]").unwrap().0;
        let dev = compile(&format!("{base}{CONTROLS}{SHARED}"))
            .unwrap()
            .device;
        let source = TENSOR
            .replace("in clk: clock", "in clk: clock, in rst: reset")
            .replace("reset none", "reset sync high(rst)")
            .replace("rd, re)", "rd, re & !we)")
            .replace("weights(wr, d, we,", "weights(rd, d, re & we,");
        for (_, mapped) in alternatives(&design(&source, DATA), &dev).unwrap() {
            let bank = mapped
                .cells
                .iter()
                .find(|c| c.kind.starts_with("ram_"))
                .unwrap();
            let mut nets = vec![0; mapped.cells.iter().map(|c| c.outputs.len()).sum()];
            for flags in 0..8 {
                let (re, we, rst) = (flags & 1, (flags >> 1) & 1, (flags >> 2) & 1);
                for cell in &mapped.cells {
                    let bit = match cell.name.as_str() {
                        "re" => re,
                        "we" => we,
                        "rst" => rst,
                        _ if cell.kind == "lut" => {
                            let index = cell.inputs.iter().fold(0, |v, (pin, &net)| {
                                v | (usize::from(nets[net]) << pin[1..].parse::<usize>().unwrap())
                            });
                            cell.params[index]
                        }
                        _ => continue,
                    };
                    nets[cell.outputs["O"]] = bit;
                }
                let en = nets[bank.inputs["EN"]];
                assert_eq!(en, re & (1 - rst));
                assert_eq!(en & nets[bank.inputs["WE"]], re & we & (1 - rst));
            }
        }
    }

    #[test]
    fn unavailable_direct_paths_keep_the_decoded_enable_and_write_candidate() {
        // Two LUTs are the only route to the enable and write pins.
        let part = MODEL.replace("bits = 9216", "bits = 9224")
            .replace("source = [0,1152]", "source = [0,1153]")
            .replace("wires = [", "wires = [\"u\",\"v\",")
            .replace("resources = [\n", "resources = [\n  \"u\",\"v\",\n")
            .replace("we=\"we\",en=\"en\"", "we=\"v\",en=\"u\"")
            .replace("sites = [", r#"sites = [
  {name="read_or_write", mode="gate", x=1, y=2, resources=["u"], pins={a="en",b="we",q="u"}, base=9216},
  {name="write", mode="gate", x=1, y=3, resources=["v"], pins={a="en",b="we",q="v"}, base=9220},"#)
            + r#"
[modes.gate]
role = "logic"
inputs = ["a","b"]
output = "q"
result = "f"
nodes = [{name="f", op="table", address=["a","b"], start=0}]
"#;
        let delivered = deliver(SOURCE, &part, None).unwrap();
        assert_eq!(
            delivered
                .circuit
                .cells
                .iter()
                .filter(|c| c.kind == "lut")
                .count(),
            2
        );
        assert_eq!(delivered.image.len(), 1165);
        // Both controls are programmed: EN is the first input, WE the conjunction.
        assert_eq!(delivered.image[1158], 0x51);
    }
}
