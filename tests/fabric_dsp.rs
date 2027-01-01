#![cfg(feature = "full-product")]

use serde_json::Value;
use std::{collections::BTreeMap, fs, process::Command};
use xumi::fabric::{
    description::compile,
    synth::{alternatives, synthesize},
    Cell, Circuit, Device, Site,
};

const DEVICE: &str = include_str!("../experiments/stage190/products/device.toml");
const LANES: &str = include_str!("../experiments/stage190/products/examples/lanes.xum");
const PINS: &str = include_str!("../experiments/stage190/products/examples/pins.json");
const RUNNING: &str = include_str!("../experiments/stage190/products/examples/running.xum");

fn integer(bits: u128, width: usize, signed: bool) -> i128 {
    let modulus = 1i128 << width;
    let n = bits as i128 & (modulus - 1);
    if signed && n >= modulus / 2 {
        n - modulus
    } else {
        n
    }
}

// The pad wires on this fixture never switch. Read the mode and both sign
// controls only from the delivered byte, not from the layout or cell kind.
fn readback(image: u8, a: u128, b: u128) -> u128 {
    assert_eq!(image & 0xf8, 0x18, "both halves must be active");
    let width = if image & 1 == 0 { 9 } else { 18 };
    let mut q = 0;
    for shift in (0..18).step_by(width) {
        let x = integer(a >> shift, width, image & 2 != 0);
        let y = integer(b >> shift, width, image & 4 != 0);
        let product = (x * y) as u128 & ((1 << (2 * width)) - 1);
        q |= product << (2 * shift);
    }
    q
}

#[test]
fn shared_sign_controls_reject_mixed_lanes_and_recover_from_the_image() {
    let root = std::env::temp_dir().join(format!("xumi-products-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    fs::write(root.join("part/device.toml"), DEVICE).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    fs::write(root.join("lanes.xum"), LANES).unwrap();
    let run = |target: &str, args: &[&str], expected: Option<u8>| {
        let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&root)
            .args([
                "implement",
                "lanes.xum",
                "--device-data",
                "part",
                "--pins",
                "pins.json",
                "--out",
                target,
            ])
            .args(args)
            .output()
            .unwrap();
        let message = String::from_utf8_lossy(&result.stderr);
        let path = root.join(target);
        assert_eq!(result.status.success(), expected.is_some(), "{message}");
        let Some(byte) = expected else {
            assert!(message.contains("E_IMPLEMENT"), "{message}");
            assert!(!path.exists());
            return;
        };
        let report: Value = serde_json::from_slice(&result.stdout).unwrap();
        assert_eq!(report["timing"], "not_verified");
        let image = fs::read(path.join("image.bit")).unwrap();
        assert_eq!(image, [byte]);
        let a = (257 << 9) | 256;
        let b = (1 << 18) - 1;
        let expected = match byte {
            0x18 => ((257 * 511) << 18) | (256 * 511),
            0x1e => (255 << 18) | 256,
            0x19 => a * b,
            0x1f => 130304,
            _ => unreachable!(),
        };
        assert_eq!(readback(image[0], a, b), expected);
        for bit in [1, 2] {
            assert_ne!(readback(image[0] ^ (1 << bit), a, b), expected);
        }
    };
    run("pair", &[], Some(0x18));
    run("retry", &["-P", "LEFT=true"], None);
    run(
        "retry",
        &["-P", "LEFT=true", "-P", "RIGHT=true"],
        Some(0x1e),
    );
    run("wide", &["-P", "WIDE=true"], Some(0x19));
    run(
        "signed",
        &["-P", "WIDE=true", "-P", "LEFT=true"],
        Some(0x1f),
    );
    fs::remove_dir_all(root).unwrap();
}

const MAC: &str = r#"
schema = 2
part = "example"
package = "none"
revision = "1"
bits = 8
resources = ["core"]
timing_source = "fixture"
wires = ["a","b","c","d","e","f","g","h","i","j","k","l","m","n","o","p","q","r"]
[recipe]
order = "lsb"
crc = "ccitt_false"
frames = [{source=[0,1]}]
[modes.adder]
role = "product"
a = ["X","Y","Z"]
b = ["L","M"]
signed_a = true
signed_b = true
pre_add = ["D","E","F"]
addend = ["A","B","C","I","J"]
output = ["R","S","T","U","V"]
arcs = [{kind="comb",from="E",to="T",delay_ps=16}]
[[sites]]
name = "one"
mode = "adder"
x = 0
y = 0
resources = ["core"]
pins = {X="a",Y="b",Z="c",L="d",M="e",D="f",E="g",F="h",A="i",B="j",C="k",I="l",J="m",R="n",S="o",T="p",U="q",V="r"}
"#;

#[test]
fn validate_shape_before_matching_and_bind_arcs_by_physical_pin() {
    for (from, to, error) in [
        ("\"D\",\"E\",\"F\"", "\"D\",\"E\"", "pre_add"),
        ("\"I\",\"J\"", "\"I\"", "addend"),
        ("\"U\",\"V\"", "\"U\"", "output"),
        ("\"L\",\"M\"", "", "nonempty"),
        ("\"L\",\"M\"", "\"L\",\"Z\"", "duplicate pin"),
        ("E=\"g\",", "", "missing pin"),
        ("from=\"E\",to=\"T\"", "from=\"T\",to=\"E\"", "timing role"),
        ("signed_b = true", "signed_b = true\nlatency = 1", "latency"),
        ("signed_a = true", "", "signed_a"),
    ] {
        let msg = compile(&MAC.replace(from, to)).unwrap_err();
        assert!(msg.contains(error), "{msg}");
    }
    let d = compile(MAC).unwrap();
    let site = &d.device.sites[0];
    assert_eq!(site.kind, "product:s3xs2+pre+post");
    assert_eq!(site.pins["D1"], 6);
    assert_eq!(site.pins["C4"], 12);
    assert_eq!(site.pins["Q2"], 15);
    assert_eq!(d.device.timing.cells[&site.kind].comb["D1"]["Q2"], 16);
}

// The remaining checks stop at mapped cells. Add logic and other arithmetic
// signatures without pretending the small MAC fixture can route them.
fn library(kinds: &[&str], logic: bool) -> Device {
    let mut d = compile(MAC).unwrap().device;
    for &kind in ["input", "output", "clock", "dff"].iter().chain(kinds) {
        d.sites.push(Site {
            kind: kind.into(),
            ..Default::default()
        });
    }
    if logic {
        d.lut_inputs = 2;
        d.sites.push(Site {
            kind: "lut".into(),
            params: vec![vec![1]; 4],
            ..Default::default()
        });
    }
    d
}

fn design(source: &str) -> xumi::ir::Design {
    xumi::compile("top.xum", source, &Default::default()).unwrap()
}

fn port(name: &str) -> (&str, usize) {
    match name.split_once('[') {
        None => (name, 0),
        Some((key, index)) => (key, index.trim_end_matches(']').parse().unwrap()),
    }
}

fn evaluate(cell: &Cell, nets: &[Option<u8>]) -> u128 {
    let value = |prefix: char| {
        cell.inputs.iter().fold(0u128, |word, (pin, &net)| {
            if let Some(bit) = pin.strip_prefix(prefix) {
                word | (u128::from(nets[net].unwrap()) << bit.parse::<usize>().unwrap())
            } else {
                word
            }
        })
    };
    if cell.kind == "lut" {
        return u128::from(cell.params[value('I') as usize]);
    }
    let mut fields = cell.kind.strip_prefix("product:").unwrap().split('+');
    let (x, y) = fields.next().unwrap().split_once('x').unwrap();
    let a = x[1..].parse().unwrap();
    let b = y[1..].parse().unwrap();
    let mut left = value('A');
    let mut add = 0;
    for field in fields {
        match field {
            "pre" => left += value('D'),
            "post" => add = value('C'),
            low if low.starts_with("low") => {
                let width: usize = low[3..].parse().unwrap();
                assert_eq!(cell.outputs.len(), width);
                assert!(width < a + b);
            }
            other => panic!("unknown product operation {other}"),
        }
    }
    let x = integer(left, a, x.starts_with('s'));
    let y = integer(value('B'), b, y.starts_with('s'));
    (x * y + add as i128) as u128
}

// Topological evaluation from the actual cell pins. Sample all outputs
// before committing any D pin. Unconnected or cyclic inputs never read 0.
struct Model<'a> {
    cells: &'a [Cell],
    nets: Vec<Option<u8>>,
}

impl<'a> Model<'a> {
    fn new(circuit: &'a Circuit) -> Self {
        let size = circuit.cells.iter().map(|c| c.outputs.len()).sum();
        let mut nets = vec![None; size];
        for cell in &circuit.cells {
            if cell.kind == "dff" {
                nets[cell.outputs["Q"]] = Some(1);
            }
        }
        Self {
            cells: &circuit.cells,
            nets,
        }
    }

    fn tick(&mut self, inputs: &[(&str, u128)]) -> BTreeMap<&'a str, u128> {
        let mut pending = Vec::new();
        for c in self.cells {
            match c.kind.as_str() {
                "input" => {
                    let (key, bit) = port(&c.name);
                    let &(_, n) = inputs.iter().find(|&&(name, _)| name == key).unwrap();
                    self.nets[c.outputs["O"]] = Some((n >> bit) as u8 & 1);
                }
                "clock" => self.nets[c.outputs["O"]] = Some(1),
                "output" | "dff" => (),
                _ => {
                    for &net in c.outputs.values() {
                        self.nets[net] = None;
                    }
                    pending.push(c);
                }
            }
        }
        while !pending.is_empty() {
            let count = pending.len();
            pending.retain(|c| {
                if c.inputs.values().any(|&id| self.nets[id].is_none()) {
                    return true;
                }
                let word = evaluate(c, &self.nets);
                for (pin, &id) in &c.outputs {
                    let (_, i) = pin.split_at(1);
                    let bit = if i.is_empty() {
                        0
                    } else {
                        i.parse::<usize>().unwrap()
                    };
                    assert!(self.nets[id].replace((word >> bit) as u8 & 1).is_none());
                }
                false
            });
            assert!(pending.len() < count, "undriven pin or cycle");
        }
        let mut updates = Vec::new();
        let mut output = BTreeMap::new();
        for c in self.cells {
            if c.kind == "output" {
                let (key, bit) = port(&c.name);
                *output.entry(key).or_default() |=
                    u128::from(self.nets[c.inputs["I"]].unwrap()) << bit;
            } else if c.kind == "dff" {
                assert_eq!(self.nets[c.inputs["CLK"]], Some(1));
                updates.push((c.outputs["Q"], self.nets[c.inputs["D"]].unwrap()));
            }
        }
        for (id, bit) in updates {
            self.nets[id] = Some(bit);
        }
        output
    }
}

#[test]
fn complementary_signs_unequal_widths_and_bits_above_the_machine_word() {
    for (width, other, op, kind, expected) in [
        (25, 18, "smul", "product:s25xs18", 1u128 << 24),
        (25, 18, "umul", "product:u25xu18", (1 << 42) - (1 << 24)),
        (65, 2, "umul", "product:u65xu2", 3 << 64),
        (65, 2, "smul", "product:s65xs2", 1 << 64),
    ] {
        let d = design(&format!(
            "module multiply(in a:uint[{width}], in b:uint[{other}], out q:uint[{}]) {{
                drive q = {op}(b, a)
            }}",
            width + other
        ));
        let c = synthesize(&d, &library(&[kind], false)).unwrap();
        assert_eq!(c.cells.iter().filter(|c| c.kind == kind).count(), 1);
        let pins = [("a", 1 << (width - 1)), ("b", (1 << other) - 1)];
        assert_eq!(Model::new(&c).tick(&pins)["q"], expected);
    }
}

#[test]
fn a_zero_leading_bit_permits_only_that_operands_sign_to_change() {
    let source = "module mix(in a:uint[2],in b:uint[2],out q:uint[5]) {
        let pad:bit = 0
        drive q=smul(cat(pad,a),b)
    }";
    let dev = library(&["product:u3xs2"], true);
    let mapped = synthesize(&design(source), &dev).unwrap();
    assert!(mapped.cells.iter().any(|c| c.kind == "product:u3xs2"));
    assert_eq!(Model::new(&mapped).tick(&[("a", 3), ("b", 2)])["q"], 26);
    let unsafe_sign = design(&source.replace("pad:bit = 0", "pad:bit = 1"));
    let mapped = synthesize(&unsafe_sign, &dev).unwrap();
    assert!(!mapped.cells.iter().any(|c| c.kind.starts_with("product:")));
    assert_eq!(Model::new(&mapped).tick(&[("a", 3), ("b", 2)])["q"], 2);
}

#[test]
fn mixed_signs_can_leave_one_product_in_logic() {
    let d = design(
        "module split(in a:uint[3], in b:uint[2], out q:uint[5], out p:uint[5]){
        drive q = umul(a,b)
        drive p = smul(a,b)
    }",
    );
    let dev = library(&["product:u3xu2", "product:s3xs2"], true);
    let covers = alternatives(&d, &dev).unwrap();
    for (label, kind) in [("signed-", "product:s3xs2"), ("unsigned-", "product:u3xu2")] {
        let (_, c) = covers
            .iter()
            .find(|(name, _)| name.starts_with(label))
            .unwrap();
        let hard: Vec<_> = c
            .cells
            .iter()
            .filter(|c| c.kind.starts_with("product:"))
            .collect();
        assert_eq!(hard.len(), 1);
        assert_eq!(hard[0].kind, kind);
        let out = Model::new(c).tick(&[("a", 7), ("b", 2)]);
        assert_eq!((out["q"], out["p"]), (14, 2));
    }
}

#[test]
fn every_cover_preserves_the_pre_sum_tap_pause_and_reset_priority() {
    let dev = library(
        &["product:s3xs2", "product:s3xs2+pre", "product:s3xs2+post"],
        true,
    );
    let candidates = alternatives(&design(RUNNING), &dev).unwrap();
    for label in ["product-", "pre-", "post-", "multiply-", "logic-"] {
        assert!(
            candidates.iter().any(|(name, _)| name.starts_with(label)),
            "{label}"
        );
    }
    for (label, c) in &candidates {
        let hard: Vec<_> = c
            .cells
            .iter()
            .filter(|c| c.kind.starts_with("product:"))
            .collect();
        if label.starts_with("logic-") {
            assert!(hard.is_empty());
        } else {
            assert_eq!(hard.len(), 1);
            if label.starts_with("product-") {
                assert_eq!(hard[0].kind, "product:s3xs2+pre+post");
            }
        }
        assert_eq!(c.cells.iter().filter(|c| c.kind == "dff").count(), 5);
        let mut m = Model::new(c);
        let mut total = 31;
        for t in 0u128..=514 {
            let (a, b, d) = (t & 7, (t >> 3) & 3, (t >> 5) & 7);
            let rst = u128::from(t == 0 || t == 257);
            let en = u128::from(rst == 0 && !t.is_multiple_of(11));
            let input = [("a", a), ("b", b), ("d", d), ("rst", rst), ("en", en)];
            let out = m.tick(&input);
            let pair = (a + d) & 7;
            assert_eq!((out["q"], out["tap"]), (total, pair), "{label} at {t}");
            if rst != 0 {
                total = 0;
            } else if en != 0 {
                let left = if pair >= 4 {
                    pair as i32 - 8
                } else {
                    pair as i32
                };
                let right = if b >= 2 { b as i32 - 4 } else { b as i32 };
                total = (total as i32 + left * right).rem_euclid(32) as u128;
            }
        }
    }
}

#[test]
fn wide_add_is_not_a_wrapping_pre_add_and_a_tapped_product_survives() {
    let d = design(
        "module paths(in x:uint[2], in y:uint[2], in b:uint[2], in c:uint[5],
        out q:uint[5], out p:uint[5]) {
        let pair = x +& y
        let term = umul(pair,b)
        drive q = term +% c
        drive p = term
    }",
    );
    let dev = library(
        &[
            "product:u3xu2+pre+post",
            "product:u3xu2+post",
            "product:u3xu2",
        ],
        true,
    );
    let mapped = synthesize(&d, &dev).unwrap();
    let kinds: Vec<_> = mapped.cells.iter().map(|c| c.kind.as_str()).collect();
    assert!(kinds.contains(&"product:u3xu2+post"));
    assert!(kinds.contains(&"product:u3xu2"));
    assert!(!kinds.contains(&"product:u3xu2+pre+post"));
    let pins = [("x", 3), ("y", 3), ("b", 3), ("c", 17)];
    let out = Model::new(&mapped).tick(&pins);
    assert_eq!((out["q"], out["p"]), (3, 18));
}

#[test]
fn packed_history_keeps_high_bits_and_in_flight_results_when_ends_clear() {
    let source = include_str!("../experiments/stage59packed/Product.xum");
    let dev = library(&["product:u8xu8"], true);
    let mapped = synthesize(&design(source), &dev).unwrap();
    assert!(mapped.cells.iter().any(|c| c.kind == "product:u8xu8"));
    assert_eq!(mapped.cells.iter().filter(|c| c.kind == "dff").count(), 64);
    let mut model = Model::new(&mapped);
    let mut history = [0; 2];
    let mut input = 0;
    let mut result = 0;
    let mut first_nonzero = None;
    for t in 0u128..16 {
        let reset = t < 5 || t == 7;
        let (a, b) = if t == 5 { (255, 31) } else { (t * 9, t * 3) };
        let outputs = model.tick(&[("a", a), ("b", b), ("rst", u128::from(reset))]);
        if t > 0 {
            assert_eq!(outputs["result"], result, "edge {t}");
            if result != 0 {
                first_nonzero.get_or_insert((t, result));
            }
        }
        result = if reset { 0 } else { history[1] };
        history = [input, history[0]];
        input = if reset { 0 } else { a * b };
    }
    assert_eq!(first_nonzero, Some((9, 0x1ee1)));
}

const QUAD_PART: &str = include_str!("../experiments/stage190/products/quad/device.toml");
const QUAD_TOP: &str = include_str!("../experiments/stage190/products/quad/quad.xum");
const QUAD_PINS: &str = include_str!("../experiments/stage190/products/quad/pins.json");

#[test]
fn short_output_requires_an_explicit_unfused_product() {
    for (change, why) in [
        ("", "output: expected 13 pins"),
        ("low_bits = 13", "low_bits"),
        ("low_bits = 0", "low_bits"),
        ("low_bits = 11", "output: expected 11 pins"),
        ("low_bits = 12\npre_add = []", "plain combinational"),
        ("low_bits = 12\naddend = []", "plain combinational"),
        ("low_bits = 12\ncascade = 'direct_out'", "plain combinational"),
        ("low_bits = 12\nregister = {clock='c', enable='e', clear='r', edge='rising', priority='clear', feedback=true}", "plain combinational"),
    ] {
        let bad = QUAD_PART.replace("low_bits = 12", change);
        let msg = compile(&bad).unwrap_err();
        assert!(msg.contains(why), "{msg}");
    }
    let desc = compile(QUAD_PART).unwrap();
    assert_eq!(desc.bindings["modes"]["u7"]["kind"], "product:u7xu6+low12");
    assert_eq!(desc.bindings["modes"]["s7"]["kind"], "product:s7xs6+low12");
    assert!(desc.bindings["modes"]["u4"]["declaration"]
        .get("low_bits")
        .is_none());
    assert_eq!(desc.bindings["modes"]["u4"]["kind"], "product:u4xu4");
}

#[test]
fn high_bits_are_not_discarded_when_another_user_reads_the_original_word() {
    let source = "module tapped(in a:uint[7], in b:uint[6], out q:uint[12], out msb:bit, out full:uint[13]) {
        let p = umul(a,b)
        drive q = slice(p,11,0)
        drive msb = bit_at(p,12)
        drive full = p
    }";
    let tap = design(source);
    let short = "product:u7xu6+low12";
    let word = "product:u7xu6";
    let dev = library(&[short], false);
    assert!(synthesize(&tap, &dev).is_err());
    for change in ["slice(p,12,1)", "slice(p,10,0)", "p"] {
        let width = match change {
            "p" => 13,
            "slice(p,10,0)" => 11,
            _ => 12,
        };
        let wrong = design(&format!(
            "module shifted(in a:uint[7],in b:uint[6],out q:uint[{width}]) {{
            let p = umul(a,b) drive q = {change}
        }}"
        ));
        assert!(synthesize(&wrong, &dev).is_err());
    }
    let both = library(&[short, word], false);
    let plans = alternatives(&tap, &both).unwrap();
    assert!(plans
        .iter()
        .any(|(_, c)| c.cells.iter().any(|s| s.kind == short)));
    assert!(plans
        .iter()
        .any(|(_, c)| c.cells.iter().all(|s| s.kind != short)));
    for (_, circuit) in plans {
        assert!(circuit.cells.iter().any(|s| s.kind == word));
        let out = Model::new(&circuit).tick(&[("a", 127), ("b", 63)]);
        assert_eq!((out["full"], out["msb"], out["q"]), (8001, 1, 3905));
    }

    let captured = design(
        "module capture(in clk:clock, in rst:bit, in a:uint[7], in b:uint[6],
                                            out q:uint[12], out saved:bit) {
        sync rising(clk) reset high(rst) {
            reg top:bit = 0
            let p = smul(a,b)
            next top = bit_at(p,12)
            drive saved = top
            drive q = slice(p,11,0)
        }
    }",
    );
    let device = library(&["product:s7xs6+low12", "product:s7xs6"], true);
    let mapped = synthesize(&captured, &device).unwrap();
    assert_eq!(mapped.cells.iter().filter(|c| c.kind == "dff").count(), 1);
    let mut model = Model::new(&mapped);
    for (rst, a, expected, q) in [(1, 0, 1, 0), (0, 127, 0, 4095), (0, 0, 1, 0), (0, 1, 0, 1)] {
        let out = model.tick(&[("a", a), ("b", 1), ("rst", rst)]);
        assert_eq!((out["saved"], out["q"]), (expected, q));
    }
}

#[test]
fn operand_swapping_preserves_the_lane_width_across_a_machine_word() {
    let wide = design(
        "module wide(in a:uint[65],in b:uint[2],out q:uint[66]) {
        drive q = slice(umul(b,a),65,0)
    }",
    );
    let c = synthesize(&wide, &library(&["product:u65xu2+low66"], false)).unwrap();
    let out = Model::new(&c).tick(&[("a", (1 << 65) - 1), ("b", 3)]);
    assert_eq!(out["q"], (1 << 65) - 3);
}

#[test]
fn a_low_slice_is_bound_to_ordered_pins_and_the_device_lock() {
    let root = std::env::temp_dir().join(format!("xumi-low-product-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    fs::write(root.join("quad.xum"), QUAD_TOP).unwrap();
    fs::write(root.join("pins.json"), QUAD_PINS).unwrap();
    let cli = |args: &[&str], expected: Option<&str>| {
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&root)
            .env_clear()
            .args(args)
            .output()
            .unwrap();
        let log = String::from_utf8_lossy(&output.stderr);
        assert_eq!(
            output.status.success(),
            expected.is_none(),
            "{args:?}: {log}"
        );
        if let Some(msg) = expected {
            assert!(log.contains(msg), "{log}");
            assert!(!root.join("retry").exists());
            return Value::Null;
        }
        serde_json::from_slice::<Value>(&output.stdout).unwrap()
    };
    let input = root.join("part/device.toml");
    fs::write(&input, QUAD_PART).unwrap();
    let package = cli(&["device", "compile", "part", "--out", "packed"], None);
    let description =
        |kind: &str| format!("schema=1\nkind='{kind}'\nname='{kind}'\nversion='1.0.0'\n");
    for kind in ["primitive", "toolchain"] {
        fs::write(root.join(format!("{kind}.toml")), description(kind)).unwrap();
    }
    fs::write(
        root.join("device.toml"),
        format!(
            "{}[config]\npart='segments'\npackage='direct'\nfabric_sha256='{}'\n",
            description("device"),
            package["fabric_sha256"].as_str().unwrap()
        ),
    )
    .unwrap();
    let manifest = "version=1\ntop='quad'\nsource='quad.xum'\n[target]\n\
                    device='device.toml'\nprimitive='primitive.toml'\ntoolchain='toolchain.toml'\n";
    fs::write(root.join("xumi.toml"), manifest).unwrap();
    cli(&["project", "xumi.toml", "--write-lock"], None);
    let implement = |dir: &str, dest: &str, extra: &[&str], expected: Option<&str>| {
        let mut args = vec![
            "implement",
            "quad.xum",
            "--device-data",
            dir,
            "--pins",
            "pins.json",
            "--out",
            dest,
        ];
        args.extend_from_slice(extra);
        let receipt = cli(&args, expected);
        if expected.is_none() {
            assert_eq!(receipt["implementation"], "native");
            assert_eq!(receipt["timing"], "not_verified");
            let circuit: Circuit =
                serde_json::from_slice(&fs::read(root.join(dest).join("circuit.json")).unwrap())
                    .unwrap();
            let image = fs::read(root.join(dest).join("image.bit")).unwrap();
            let [byte] = image[..] else {
                panic!("expected one byte")
            };
            let signed = !extra.is_empty();
            assert_eq!(byte, if signed { 0x1f } else { 0x0f });
            let mut model = Model::new(&circuit);
            let a = (127 << 12) | 0xf82;
            let b = (63 << 12) | 0xf33;
            let value = model.tick(&[("a", a), ("b", b)])["q"];
            assert_eq!(
                value,
                if signed {
                    0x0000_0101_e806
                } else {
                    0x000f_41e1_1806
                }
            );
        }
    };
    implement("part", "original", &[], None);
    implement(
        "part",
        "retry",
        &["-P", "MAIN=true"],
        Some("configuration bit 4"),
    );
    implement(
        "part",
        "retry",
        &["--opt", "area-2"],
        Some("no eligible candidate"),
    );
    implement(
        "packed",
        "signed",
        &["-P", "MAIN=true", "-P", "SMALL=true"],
        None,
    );
    let locked = [
        "implement",
        "xumi.toml",
        "--locked",
        "--device-data",
        "part",
        "--pins",
        "pins.json",
        "--out",
        "retry",
    ];
    let swapped = QUAD_PART.replace("\"z10\",\"z11\"", "\"z11\",\"z10\"");
    fs::write(&input, swapped).unwrap();
    cli(&locked, Some("fabric_sha256"));
    implement("part", "retry", &[], Some("E_IMPLEMENT"));
    fs::write(&input, QUAD_PART).unwrap();
    cli(&locked, None);
    assert_eq!(fs::read(root.join("retry/image.bit")).unwrap(), [0x0f]);
    fs::remove_dir_all(root).unwrap();
}

// This fixture has fixed pad wiring. The byte, not the chosen cell kind,
// determines whether all four lanes are active and how to extend the inputs.
fn quad_readback(byte: u8, a: u128, b: u128) -> Option<u128> {
    if byte & 0xef != 0x0f {
        return None;
    }
    let signed = byte & 16 != 0;
    let mut q = 0;
    for (start, offset, aw, bw, width) in [
        (0, 0, 4, 4, 8),
        (4, 8, 4, 4, 8),
        (8, 16, 4, 4, 8),
        (12, 24, 7, 6, 12),
    ] {
        let p = integer(a >> start, aw, signed) * integer(b >> start, bw, signed);
        q |= (p.rem_euclid(1 << width) as u128) << offset;
    }
    Some(q)
}

#[test]
fn a_single_sign_bit_drives_all_four_products_in_the_delivered_byte() {
    for signed in [false, true] {
        let source = QUAD_TOP.replace("bool = false", &format!("bool = {signed}"));
        let design = design(&source);
        let desc = compile(QUAD_PART).unwrap();
        let board: Value = serde_json::from_str(QUAD_PINS).unwrap();
        let pins = serde_json::from_value(board["pins"].clone()).unwrap();
        let view = xumi::fabric::pir::Synthesis {
            design: &design,
            timing: &Default::default(),
        };
        let result = view.run(&desc, &pins, 1, None).unwrap();
        let [byte] = result.image[..] else {
            panic!("expected a single configuration byte")
        };
        let pattern = ((127 << 12) | 0xf82, (63 << 12) | 0xf33);
        let expected = if signed {
            0x0000_0101_e806
        } else {
            0x000f_41e1_1806
        };
        assert_eq!(quad_readback(byte, pattern.0, pattern.1), Some(expected));
        for i in 0..8 {
            assert_ne!(
                quad_readback(byte ^ (1 << i), pattern.0, pattern.1),
                Some(expected)
            );
        }
        let mut model = Model::new(&result.circuit);
        for (shift, place, lw, rw, bits) in [
            (0, 0, 4, 4, 8),
            (4, 8, 4, 4, 8),
            (8, 16, 4, 4, 8),
            (12, 24, 7, 6, 12),
        ] {
            let mask = (1u128 << bits) - 1;
            for a in 0..1u128 << lw {
                for b in 0..1u128 << rw {
                    let extend = |x: u128, width| {
                        let sign = if signed { 1i128 << (width - 1) } else { 0 };
                        (x as i128 ^ sign) - sign
                    };
                    let expected = (extend(a, lw) * extend(b, rw)) as u128 & mask;
                    let (a, b) = (a << shift, b << shift);
                    let decoded = quad_readback(byte, a, b).unwrap();
                    assert_eq!(decoded, expected << place);
                    let observed = model.tick(&[("a", a), ("b", b)])["q"];
                    assert_eq!(observed, decoded);
                }
            }
        }
    }
}
