//! An editable truth table must not displace the fixed cones that feed its
//! consumer. Every internal wire in this fixture has exactly one source.
use serde_json::Value;
use std::collections::BTreeMap;
use xumi::fabric::{
    description::{compile, Description},
    pir::{Delivery, Synthesis},
    Cell, Net,
};

const PART: &str = include_str!("../experiments/stage187/logic/scarce/device.toml");
const SOURCE: &str = include_str!("../experiments/stage187/logic/scarce/compare.xum");
const PINS: &str = include_str!("../experiments/stage187/logic/scarce/pins.json");

fn deliver(part: &Description, source: &str, key: Option<u32>) -> Result<Delivery, String> {
    let board: Value = serde_json::from_str(PINS).unwrap();
    let pins = serde_json::from_value(board["pins"].clone()).unwrap();
    let params = key.into_iter().map(|k| ("KEY".into(), k.into())).collect();
    let design = xumi::compile("compare.xum", source, &params).unwrap();
    Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(part, &pins, 1, None)
}

fn placed<'a>(part: &'a Description, result: &'a Delivery) -> BTreeMap<&'a str, &'a Cell> {
    assert!(result.layout.routes.values().all(Vec::is_empty));
    let cells = &result.circuit.cells;
    assert_eq!(cells.len(), result.layout.sites.len());
    let sites: BTreeMap<_, _> = result
        .layout
        .sites
        .iter()
        .zip(cells)
        .map(|(&i, cell)| (part.device.sites[i].name.as_str(), cell))
        .collect();
    assert_eq!(sites.len(), cells.len());
    sites
}

// Decode by address, not in the order the mapper enumerated its cuts.
fn inputs(cell: &Cell, wires: &[Net]) {
    assert_eq!(cell.inputs.len(), wires.len());
    for (i, &net) in wires.iter().enumerate() {
        assert_eq!(cell.inputs[&format!("I{i}")], net, "{}", cell.name);
    }
}

fn fixed(cell: &Cell, wires: &[Net], row: usize) -> Net {
    inputs(cell, wires);
    assert!(cell.params.is_empty());
    let bits = cell.kind.strip_prefix("truth:").unwrap().as_bytes();
    assert_eq!(bits.len(), 1 << wires.len());
    for (i, &value) in bits.iter().enumerate() {
        assert_eq!(value, if i == row { b'1' } else { b'0' });
    }
    cell.outputs["O"]
}

fn matches(image: &[u8], word: u32) -> bool {
    // The full comparator accepts exactly one 23-bit word. The two-byte
    // image supplies bits 10..13 only; the fixed gates own the rest.
    let address = (word >> 10) & 15;
    (word & !(15 << 10)) == 5_996_927
        && u16::from_le_bytes(image.try_into().unwrap()) & (1 << address) != 0
}

fn compare(part: &Description, result: &Delivery, key: u32, programmable: bool) {
    let sites = placed(part, result);
    assert_eq!(sites.len(), 23 + 1 + 7);
    let q: [Net; 23] = std::array::from_fn(|i| {
        let input = sites[format!("q{i}").as_str()];
        assert_eq!(input.name, format!("count[{i}]"));
        input.outputs["O"]
    });
    let ten = sites["ten"];
    let match_key = if programmable {
        inputs(ten, &q[10..14]);
        assert_eq!(ten.kind, "lut");
        assert_eq!(ten.params.len(), 16);
        for (row, &bit) in ten.params.iter().enumerate() {
            assert_eq!(bit, u8::from(row == key as usize));
        }
        ten.outputs["O"]
    } else {
        fixed(ten, &q[10..14], 3)
    };
    let nibble = fixed(sites["nibble"], &q[2..6], 15);
    let middle = fixed(sites["middle"], &[q[6], q[7], q[8], q[9], match_key], 21);
    let bottom = fixed(sites["bottom"], &[q[0], q[1], q[22], nibble, middle], 31);
    let eighteen = fixed(sites["eighteen"], &q[18..22], 6);
    let upper = fixed(sites["upper"], &[q[14], q[15], q[16], q[17], eighteen], 30);
    let hit = fixed(sites["terminal"], &[bottom, upper], 3);
    assert_eq!(sites["tick"].inputs["I"], hit);

    let target = 5_996_927 + key * 1024;
    assert_eq!(result.image, (1u16 << key).to_le_bytes());
    assert!(matches(&result.image, target));
    for i in 0..23 {
        assert!(!matches(&result.image, target ^ (1 << i)), "bit {i}");
    }
    let mut damaged = result.image.clone();
    damaged[(key / 8) as usize] ^= 1 << (key % 8);
    assert!(!matches(&damaged, target));
}

#[test]
fn replacing_one_fixed_gate_by_a_table_keeps_the_original_wiring() {
    let baseline = PART.replace(
        r#"mode="lookup",base=0,"#,
        r#"mode="constant_key",writes=[{bit=3,value=true}],"#,
    ) + r#"constant_key = {role="fixed",inputs=["a","b","c","d"],output="p",truth="0001000000000000"}"#;
    let fixed_part = compile(&baseline).unwrap();
    let original = deliver(&fixed_part, SOURCE, None).unwrap();
    compare(&fixed_part, &original, 3, false);
    assert!(deliver(&fixed_part, SOURCE, Some(0)).is_err());

    let part = compile(PART).unwrap();
    let initial = deliver(&part, SOURCE, None).unwrap();
    compare(&part, &initial, 3, true);
    assert_eq!(initial.image, original.image);
    for key in [0, 2, 1, 4, 3] {
        let result = deliver(&part, SOURCE, Some(key)).unwrap();
        compare(&part, &result, key, true);
        if key == 3 {
            assert_eq!(result.image, initial.image);
            assert_eq!(result.circuit, initial.circuit);
            assert_eq!(result.layout.sites, initial.layout.sites);
        }
    }
}

#[test]
fn the_table_cannot_fix_a_disconnected_or_incompatible_consumer() {
    let missing = PART
        .lines()
        .filter(|line| !line.contains(r#"name="ten""#))
        .collect::<Vec<_>>()
        .join("\n");
    for bad in [
        missing,
        PART.replace(r#",e="ten""#, r#",e="nibble""#),
        PART.replace(r#"truth="0000001000000000""#, r#"truth="0000001100000000""#),
    ] {
        let part = compile(&bad).unwrap();
        assert!(deliver(&part, SOURCE, None).is_err());
    }
    let restored = compile(PART).unwrap();
    compare(
        &restored,
        &deliver(&restored, SOURCE, None).unwrap(),
        3,
        true,
    );
}

#[test]
fn a_separate_output_inverter_must_not_replace_comparator_inputs() {
    let device = PART
        .replace("wires = [", "wires = [\"inv\",")
        .replace("resources = [", "resources = [\"inv\",\"aux\",")
        .replace(
            "sites = [",
            r#"sites = [
    {name="flip",mode="inv",x=1,y=5,resources=["inv"],pins={i="q0",o="inv"}},
    {name="aux",mode="put",x=2,y=5,resources=["aux"],pad="aux",pins={p="inv"}},
    {name="unused_mask",mode="mask",x=2,y=6,resources=["inv"],pins={i="q1",j="q0",o="inv"}},
    {name="unused_xor",mode="xor",x=2,y=7,resources=["inv"],pins={i="q1",j="q2",o="inv"}},
"#,
        )
        + r#"inv={role="fixed",inputs=["i"],output="o",truth="10"}
xor={role="fixed",inputs=["i","j"],output="o",truth="0110"}
mask={role="fixed",inputs=["i","j"],output="o",truth="0100"}"#;
    let part = compile(&device).unwrap();
    let source = SOURCE
        .replace("out tick: bit", "out tick: bit, out aux: bit")
        .replace(
            "drive tick",
            "drive aux = !bit_at(count, 0)\n    drive tick",
        );
    let mut board: Value = serde_json::from_str(PINS).unwrap();
    board["pins"]["aux"] = "aux".into();
    let pins = serde_json::from_value(board["pins"].clone()).unwrap();
    for key in [3u32, 0, 2, 1, 4, 3] {
        let design =
            xumi::compile("side.xum", &source, &[("KEY".into(), key.into())].into()).unwrap();
        let result = Synthesis {
            design: &design,
            timing: &Default::default(),
        }
        .run(&part, &pins, 1, None)
        .unwrap();
        let sites = placed(&part, &result);
        assert_eq!(sites.len(), 33);
        let inv = fixed(sites["flip"], &[sites["q0"].outputs["O"]], 0);
        assert_eq!(sites["aux"].inputs["I"], inv);
        assert_eq!(result.image, (1u16 << key).to_le_bytes());
        assert!(matches(&result.image, 5_996_927 + key * 1024));
    }
}

#[test]
fn a_masked_parity_needs_the_lut_and_the_fixed_gate_even_if_one_lut_would_fit() {
    // The enable cannot reach the LUT. Keep the four-input cut for devices
    // that can route it, but also offer the two-stage solution here.
    let mask = PART.replace(r#"c="bottom",d="upper""#, r#"c="q0",d="ten""#);
    let part = compile(&mask).unwrap();
    let source = "module parity(in count:uint[23], out tick:bit) {
        let odd = bit_at(count,10) ^ bit_at(count,11) ^ bit_at(count,12)
        drive tick = bit_at(count,0) & odd
    }";
    let result = deliver(&part, source, None).unwrap();
    let sites = placed(&part, &result);
    assert_eq!(sites.len(), 23 + 1 + 2);
    let data = sites["ten"];
    assert_eq!(data.kind, "lut");
    inputs(
        data,
        &["q10", "q11", "q12"].map(|name| sites[name].outputs["O"]),
    );
    let gate = fixed(
        sites["terminal"],
        &[sites["q0"].outputs["O"], data.outputs["O"]],
        3,
    );
    assert_eq!(sites["tick"].inputs["I"], gate);
    assert_eq!(result.image, [0x96, 0x96]);
    for x in 0u8..32 {
        let parity = result.image[usize::from((x >> 3) & 1)] >> (x & 7) & 1;
        let enabled = x & 16 != 0;
        assert_eq!(
            enabled && parity == 1,
            enabled && (x & 7).count_ones() & 1 == 1
        );
    }
}
