//! Recover both structures from bytes and the hand-wired fixture, never
//! from the solver's routes, parameter list or reported assignment.
use serde_json::Value;
use std::fs;
use std::path::Path;
use std::process::Command;
use xumi::fabric::{description::compile, synth::alternatives};

const TREE: &str = include_str!("../experiments/stage187/structures/tree/device.toml");
const SAMPLED: &str = include_str!("../experiments/stage187/structures/sampled/device.toml");
const CAPTURE: &str = include_str!("../experiments/stage187/structures/sampled/demo.xum");

fn run(part: &str, edit: (&str, &str)) -> (u16, Value) {
    let temp = std::env::temp_dir().join(format!("xumi-structures-{part}-{}", std::process::id()));
    fs::create_dir(&temp).unwrap();
    let dir = Path::new("experiments/stage187/structures").join(part);
    let text = fs::read_to_string(dir.join("demo.xum")).unwrap();
    assert!(text.contains(edit.0));
    let top = temp.join("demo.xum");
    fs::write(&top, text.replace(edit.0, edit.1)).unwrap();
    let out = temp.join("out");
    let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("implement")
        .arg(top)
        .arg("--device-data")
        .arg(&dir)
        .arg("--pins")
        .arg(dir.join("pins.json"))
        .arg("--out")
        .arg(&out)
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let bytes = fs::read(out.join("image.bit")).unwrap();
    let report = serde_json::from_slice(&result.stdout).unwrap();
    fs::remove_dir_all(&temp).unwrap();
    (u16::from_le_bytes(bytes.try_into().unwrap()), report)
}

fn tree_error(bits: u16, invert: bool) -> Option<u16> {
    (0..16).find(|&row| {
        let a = row & 1;
        let b = row >> 1 & 1;
        let c = row >> 2 & 1;
        let d = row >> 3 & 1;
        let left = bits >> [3u16, 0, 1, 2][(b + 2 * a) as usize] & 1;
        let right = bits >> (4 + c + 2 * d) & 1;
        let q = bits >> (8 + right + 2 * left) & 1;
        q != ((a & !b) & ((c & !d) ^ u16::from(invert)))
    })
}

#[test]
fn named_tree_recovers_two_local_functions_and_a_reversed_root() {
    let (image, report) = run("tree", ("!(c", "!(c"));
    assert_eq!(tree_error(image, true), None);
    assert_eq!(image, 0x8422);
    assert_eq!(tree_error(image ^ (1 << 10), true), Some(1));
    assert_eq!(report["resources"]["table_tree:2,2"], 1);
    let mut paths: Vec<_> = report["timing_analysis"]["paths"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| p["delay_ps"].as_u64().unwrap())
        .collect();
    paths.sort_unstable();
    assert_eq!(paths, [6, 7, 8, 9]);
    let (change, _) = run("tree", ("!(c", "(c"));
    assert_eq!(tree_error(change, false), None);
    assert_eq!(change, 0x8822);
    assert_eq!(run("tree", ("!(c", "!(c")).0, image);
}

fn sampled_error(bits: u16) -> Option<u16> {
    let mut held = None;
    let mut clock = false;
    for row in 0..8u16 {
        let expected = ((row & 1) & !(row >> 1 & 1)) ^ (row >> 2);
        // Sample once, change the external inputs while high, then fall.
        for (level, input) in [(true, row), (true, row ^ 7), (false, row ^ 7)] {
            if bits & 0x8100 == 0x8100 && !clock && level {
                let address = (input >> 2) | ((input & 3) << 1);
                let offset = [0u16, 7, 2, 6, 4, 5, 1, 3][address as usize];
                held = Some((bits >> offset) & 1);
            }
            clock = level;
            if held != Some(expected) {
                return Some(row);
            }
        }
    }
    None
}

#[test]
fn register_input_cut_needs_neither_a_standalone_lut_nor_a_standalone_ff() {
    let expr = "(a & !b) ^ c";
    let (image, report) = run("sampled", (expr, expr));
    assert_eq!(sampled_error(image), None);
    assert_eq!(image, 0x81ac);
    assert_eq!(sampled_error(image ^ 4), Some(1));
    assert_eq!(sampled_error(image ^ 256), Some(0));
    assert_eq!(report["resources"]["registered_table"], 1);
    for absent in ["lut", "dff"] {
        assert!(report["resources"].get(absent).is_none());
    }
    let arcs = report["timing_analysis"]["arcs"].as_array().unwrap();
    for (kind, from, to, delay) in [
        ("setup", "I0", "CLK", 3),
        ("setup", "I1", "CLK", 4),
        ("setup", "I2", "CLK", 5),
        ("tcq", "CLK", "Q", 6),
    ] {
        assert!(arcs.iter().any(|a| a["kind"] == kind
            && a["from"] == from
            && a["to"] == to
            && a["delay_ps"] == delay));
    }
    assert_eq!(run("sampled", (expr, "a")).0, 0x814e);
    assert_eq!(run("sampled", (expr, expr)).0, image);
}

#[test]
fn falling_table_cannot_absorb_a_rising_register_or_the_reverse() {
    let part = compile(&SAMPLED.replace("rising", "falling")).unwrap();
    let rising = xumi::compile("rise.xum", CAPTURE, &Default::default()).unwrap();
    let falling = xumi::compile(
        "fall.xum",
        &CAPTURE.replace("rising", "falling"),
        &Default::default(),
    )
    .unwrap();
    let original = compile(SAMPLED).unwrap();
    assert!(alternatives(&rising, &part.device).is_err());
    assert!(alternatives(&falling, &original.device).is_err());
    let covers = alternatives(&falling, &part.device).unwrap();
    let table = covers[0]
        .1
        .cells
        .iter()
        .find(|c| c.kind == "registered_table_falling")
        .unwrap();
    let clock = covers[0].1.cells.iter().find(|c| c.name == "clk").unwrap();
    assert_eq!(table.inputs["CLK"], clock.outputs["O"]);
    for i in 0..8 {
        let (a, b, c) = (i & 1, (i >> 1) & 1, i >> 2);
        assert_eq!(table.params[i], ((a & !b) ^ c) as u8);
    }
}

#[test]
fn sampled_output_cannot_act_as_a_combinational_tap() {
    let source = CAPTURE
        .replace("out q:bit @d", "out q:bit @d, out tap:bit @d")
        .replace(
            "drive q = saved",
            "drive q = saved\n        drive tap = (a & !b) ^ c",
        );
    let design = xumi::compile("tap.xum", &source, &Default::default()).unwrap();
    let device = compile(SAMPLED).unwrap().device;
    let error = alternatives(&design, &device).unwrap_err();
    assert!(error.contains("no matching table"), "{error}");
}

#[test]
fn declarations_validate_topology_and_timing_before_mapping() {
    for (device, from, to, expected) in [
        (TREE, "[\"right\",\"left\"]", "[\"right\"]", "unused leaf"),
        (
            TREE,
            "[\"right\",\"left\"]",
            "[\"root\",\"left\"]",
            "distinct leaf",
        ),
        (
            TREE,
            "[\"B\",\"A\"]",
            "[\"C\",\"A\"]",
            "repeated leaf input",
        ),
        (TREE, "offsets=[3,0,1,2]", "offsets=[3,0,1]", "4 offsets"),
        (
            TREE,
            "kind=\"comb\", from=\"A\"",
            "kind=\"setup\", from=\"A\"",
            "timing role",
        ),
        (SAMPLED, "rising", "both", "edge"),
        (SAMPLED, "to=\"capture\"", "to=\"held\"", "timing role"),
        (SAMPLED, "from=\"capture\"", "from=\"A\"", "timing role"),
        (SAMPLED, "name=\"data\"", "name=\"capture\"", "clock"),
    ] {
        let message = compile(&device.replace(from, to)).unwrap_err();
        assert!(message.contains(expected), "{message}");
    }
    for (device, alias, expected) in [
        (
            TREE.replace("start=8", "start=7"),
            "aliased tree offset 7",
            ["configuration bit 7:", "physical row 0;", "physical row 3;"],
        ),
        (
            SAMPLED.replace("[0,7,2,6", "[0,6,2,6"),
            "aliased parameter offset 6",
            ["configuration bit 6:", "physical row 1;", "physical row 3;"],
        ),
    ] {
        let msg = compile(&device).unwrap_err();
        for text in [alias].into_iter().chain(expected) {
            assert!(msg.contains(text), "expected {text:?} in {msg}");
        }
    }
    let permuted = TREE.replace("[\"A\",\"B\",\"C\",\"D\"]", "[\"A\",\"C\",\"B\",\"D\"]");
    let tree = compile(&permuted).unwrap();
    let mode = &tree.bindings["modes"]["join"];
    assert_eq!(mode["ports"]["I1"], "B");
    assert_eq!(mode["ports"]["I2"], "C");
    assert_eq!(tree.device.sites[5].params.len(), 12);
    let sampled = compile(SAMPLED).unwrap();
    assert_eq!(sampled.device.sites[5].pins["CLK"], 4);
}
