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
