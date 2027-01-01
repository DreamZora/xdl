//! A discarded register must never win the last accumulator lane.
#![cfg(all(feature = "full-product", feature = "reset-budgets"))]

use std::{collections::BTreeSet, fs, process::Command};
use xumi::fabric::{description, synth::alternatives, Site};

const PAIR: &str = include_str!("../experiments/stage190/products/chain/fft_pair.xum");
const DEVICE: &str = include_str!("../experiments/stage190/products/chain/device.toml");
const TIMING: &str = include_str!("../experiments/stage190/products/chain/fft_pair.xumt");
const PINS: &str = include_str!("../experiments/stage190/products/chain/pins.json");

#[test]
fn dead_feedback_cannot_take_a_direct_chain_but_an_observed_tap_still_needs_it() {
    let root = std::env::temp_dir().join(format!("xumi-live-pair-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("target-data")).unwrap();
    fs::write(root.join("target-data/device.toml"), DEVICE).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    fs::write(root.join("fft_pair.xumt"), TIMING).unwrap();
    let run = |name: &str, text: &str, expected: bool| {
        fs::write(root.join("fft_pair.xum"), text).unwrap();
        let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&root)
            .args([
                "implement",
                "fft_pair.xum",
                "--timing",
                "fft_pair.xumt",
                "--pins",
                "pins.json",
                "--device-data",
                "target-data",
                "--opt",
                "area-3",
                "--out",
                name,
            ])
            .output()
            .unwrap();
        let diagnostic = String::from_utf8_lossy(&result.stderr);
        assert_eq!(result.status.success(), expected, "{name}: {diagnostic}");
        let out = root.join(name);
        if expected {
            assert_eq!(fs::read(out.join("image.bit")).unwrap(), [0x7f]);
            let circuit: xumi::fabric::Circuit =
                serde_json::from_slice(&fs::read(out.join("circuit.json")).unwrap()).unwrap();
            let lane = circuit
                .cells
                .iter()
                .find(|c| c.kind.starts_with("clocked_product:"))
                .unwrap();
            assert_eq!(lane.name, "total");
            for i in 0..10 {
                let q = circuit
                    .cells
                    .iter()
                    .find(|c| c.name == format!("q[{i}]"))
                    .unwrap();
                assert_eq!(q.inputs["I"], lane.outputs[&format!("Q{i}")]);
            }
        } else {
            assert!(diagnostic.contains("E_IMPLEMENT"), "{diagnostic}");
            assert!(!out.exists());
        }
    };
    let reg = "reg total: uint[10] = 0";
    let dead = "reg unused_state: uint[10] = 0";
    let before = PAIR
        .replace(reg, &format!("{dead}\n{reg}"))
        .replace("let first =", "let unused_term = smul(dx, w)\nlet first =")
        .replace(
            "next total =",
            "next unused_state = en ? unused_state +% term : unused_state\nnext total =",
        )
        .replace("drive q = total", "let visible = total\ndrive q = visible");
    let after = before.replace(&format!("{dead}\n{reg}"), &format!("{reg}\n{dead}"));
    run("original", PAIR, true);
    run("before", &before, true);
    run("after", &after, true);
    run(
        "both",
        &before.replace("visible = total", "visible = total ^ unused_state"),
        false,
    );
    run("recovered", PAIR, true);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn either_live_product_can_claim_the_only_lane_regardless_of_binding_order() {
    let mut device = description::compile(DEVICE).unwrap().device;
    device.sites.push(Site {
        kind: "product:u2xu2".into(),
        ..Site::default()
    });
    device.sites.push(Site {
        kind: "lut".into(),
        params: vec![vec![1]; 4],
        ..Site::default()
    });
    let a = "let left = umul(x, y)";
    let b = "let right = umul(y, z)";
    for (first, second) in [(a, b), (b, a)] {
        let source = format!(
            "module paired_products(in x:uint[2],in y:uint[2],in z:uint[2],out q:uint[4],out p:uint[4]) {{
             {first}
             {second}
             drive q = left
             drive p = right
        }}"
        );
        let design = xumi::compile("paired_products.xum", &source, &Default::default()).unwrap();
        let mut owners = BTreeSet::new();
        for (_, circuit) in alternatives(&design, &device).unwrap() {
            let Some(lane) = circuit.cells.iter().find(|c| c.kind == "product:u2xu2") else {
                continue;
            };
            let driver = |pin: &str| {
                circuit
                    .cells
                    .iter()
                    .find(|c| c.outputs.get("O") == Some(&lane.inputs[pin]))
                    .unwrap()
                    .name
                    .clone()
            };
            let inputs = [driver("A0"), driver("A1"), driver("B0"), driver("B1")];
            let owner = if inputs == ["x[0]", "x[1]", "y[0]", "y[1]"] {
                "q"
            } else {
                assert_eq!(inputs, ["y[0]", "y[1]", "z[0]", "z[1]"]);
                "p"
            };
            for i in 0..4 {
                let q = circuit
                    .cells
                    .iter()
                    .find(|c| c.name == format!("{owner}[{i}]"))
                    .unwrap();
                assert_eq!(q.inputs["I"], lane.outputs[&format!("Q{i}")]);
            }
            owners.insert(owner);
        }
        assert_eq!(owners, BTreeSet::from(["p", "q"]));
    }
}

#[test]
fn a_register_reached_only_through_a_synchronizer_keeps_its_whole_driver_cone() {
    let source = "module crossed(
        in src:clock, in dst:clock, in a:uint[2] @s, in b:uint[2] @s, out q:bit @d
    ) {
        domain s = rising(src) reset none
        domain d = rising(dst) reset none
        sync s {
            reg product:uint[4]
            reg held:bit
            let carry=bit_at(product,3)
            next product=umul(a,b)
            next held=carry
        }
        sync d {
            sync_level copied=held
            drive q=copied
        }
    }";
    let design = xumi::compile("crossed.xum", source, &Default::default()).unwrap();
    let mut device = description::compile(DEVICE).unwrap().device;
    for kind in ["product:u2xu2", "dff"] {
        device.sites.push(Site {
            kind: kind.into(),
            ..Site::default()
        });
    }
    let circuit = xumi::fabric::synth::synthesize(&design, &device).unwrap();
    let input = |name: &str, pin: &str| {
        let cell = circuit.cells.iter().find(|c| c.name == name).unwrap();
        let net = cell.inputs[pin];
        circuit
            .cells
            .iter()
            .find(|c| c.outputs.values().any(|&id| id == net))
            .unwrap()
    };
    assert_eq!(input("q", "I").name, "copied");
    assert_eq!(input("copied", "D").name, "copied$meta");
    assert_eq!(input("copied$meta", "D").name, "held");
    assert_eq!(input("held", "D").name, "product[3]");
    assert_eq!(input("product[3]", "D").kind, "product:u2xu2");
}

#[test]
fn memory_write_data_can_be_the_only_reader_of_a_registered_product() {
    use std::collections::BTreeMap;
    use xumi::project::Project;
    let source = "module stored(in clk:clock, in x:uint[2] @d, in y:uint[2] @d, in we:bit @d, in addr:uint[2] @d, out q:uint[4] @d) {
        domain d = rising(clk) reset none
        sync d {
            reg product:uint[4]
            ram data:uint[4] depth 4 init DATA
            port prior=read_old(data,addr,we)
            write data(addr,product,we)
            next product=umul(x,y)
            drive q=prior
        }
    }";
    let design = Project::default()
        .build_with_images(
            &BTreeMap::from([("stored.xum".into(), source.into())]),
            "stored.xum",
            &Default::default(),
            &[],
            &BTreeMap::from([("DATA".into(), "0\n0\n0\n0\n".into())]),
        )
        .unwrap()
        .simulation_design()
        .unwrap();
    let mut device = description::compile(DEVICE).unwrap().device;
    let ram = "ram_old_4x4:we-high:mask-none";
    for kind in ["product:u2xu2", "dff", ram] {
        device.sites.push(Site {
            kind: kind.into(),
            ..Site::default()
        });
    }
    let circuit = xumi::fabric::synth::synthesize(&design, &device).unwrap();
    let cell = |kind: &str| circuit.cells.iter().find(|c| c.kind == kind).unwrap();
    for i in 0..4 {
        let reg = circuit
            .cells
            .iter()
            .find(|c| c.name == format!("product[{i}]"))
            .unwrap();
        assert_eq!(
            reg.inputs["D"],
            cell("product:u2xu2").outputs[&format!("Q{i}")]
        );
        assert_eq!(cell(ram).inputs[&format!("D{i}")], reg.outputs["Q"]);
    }
}
