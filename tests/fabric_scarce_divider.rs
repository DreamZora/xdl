//! The comparison, ten clear paths, lamp and registered output must all
//! coexist. A candidate that implements only the comparator is insufficient.
use serde_json::Value;
use std::collections::BTreeMap;
use xumi::fabric::{
    description::{compile, Description},
    pir::{Delivery, Synthesis},
    Cell, Net, PinMap,
};

const PART: &str = include_str!("../experiments/stage187/logic/scarce/feedback/device.toml");
const PINS: &str = include_str!("../experiments/stage187/logic/scarce/feedback/pins.json");
const SOURCE: &str = include_str!("../experiments/stage197/tdcarry/divider.xum");

fn deliver(part: &Description, source: &str, key: u32) -> Result<Delivery, String> {
    let board: Value = serde_json::from_str(PINS).unwrap();
    let mut pins: PinMap = serde_json::from_value(board["pins"].clone()).unwrap();
    let design =
        xumi::compile("divider.xum", source, &[("KEY".into(), key.into())].into()).unwrap();
    if !design.signals.iter().any(|s| s.name == "q") {
        pins.retain(|key, _| !key.starts_with("q["));
    }
    Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(part, &pins, 1, None)
}

// Pins and persistent state are identified by their actual placement. The
// one programmable truth is recovered from the output bytes, not the IR.
fn wiring<'a>(
    part: &'a Description,
    result: &'a Delivery,
    key: u32,
    probes: bool,
) -> BTreeMap<&'a str, &'a Cell> {
    let cells = &result.circuit.cells;
    assert_eq!(cells.len(), if probes { 79 } else { 56 });
    assert_eq!(cells.len(), result.layout.sites.len());
    assert!(result.layout.routes.values().all(Vec::is_empty));
    let sites: BTreeMap<_, _> = result
        .layout
        .sites
        .iter()
        .zip(cells)
        .map(|(&index, cell)| (part.device.sites[index].name.as_str(), cell))
        .collect();
    assert_eq!(sites.len(), cells.len());
    let clk = sites["clk"].outputs["O"];
    let key_n = sites["key_n"].outputs["O"];
    let clear = sites["release"].outputs["Q"];
    assert_eq!(sites["zero"].kind, "truth:0");
    for (stage, input) in [
        ("stage", sites["zero"].outputs["O"]),
        ("release", sites["stage"].outputs["Q"]),
    ] {
        assert_eq!(sites[stage].kind, "adff_low_1");
        assert_eq!(
            sites[stage].inputs,
            BTreeMap::from([
                ("CLK".into(), clk),
                ("D".into(), input),
                ("ARST".into(), key_n)
            ])
        );
    }

    let q: [Net; 23] = std::array::from_fn(|i| {
        let register = sites[format!("reg{i}").as_str()];
        assert_eq!(register.name, format!("count[{i}]"));
        assert_eq!(register.kind, "adff_high_0");
        let output = register.outputs["Q"];
        if probes {
            assert_eq!(sites[format!("q{i}").as_str()].inputs["I"], output);
        }
        output
    });
    let table = sites["ten"];
    assert_eq!(table.kind, "lut");
    assert_eq!(table.inputs.len(), 4);
    for i in 0..4 {
        assert_eq!(table.inputs[&format!("I{i}")], q[i + 10]);
    }
    assert_eq!(result.image, (1u16 << key).to_le_bytes());
    assert_eq!(table.params.len(), 16);
    for (row, &value) in table.params.iter().enumerate() {
        assert_eq!(value, u8::from(row == key as usize));
    }

    let tick = sites["terminal"].outputs["O"];
    let mut carry = None;
    let mut bit = 0;
    for index in 0..6 {
        let segment = sites[format!("add{index}").as_str()];
        let width = if index == 0 { 3 } else { 4 };
        let start = if index == 0 { "1" } else { "in" };
        let exit = if index == 5 { "sum" } else { "out" };
        assert_eq!(segment.kind, format!("adder:{width}:a:{start}:{exit}"));
        assert_eq!(segment.inputs.get("CI").copied(), carry);
        for lane in 0..width {
            assert_eq!(segment.inputs[&format!("A{lane}")], q[bit]);
            let sum = segment.outputs[&format!("Q{lane}")];
            let reg = sites[format!("reg{bit}").as_str()];
            let data = if 6_000_000u32 & (1 << bit) == 0 {
                sum
            } else {
                let gate = sites[format!("clear{bit}").as_str()];
                assert_eq!(gate.kind, "truth:0100");
                assert_eq!([gate.inputs["I0"], gate.inputs["I1"]], [sum, tick]);
                gate.outputs["O"]
            };
            assert_eq!(
                reg.inputs,
                BTreeMap::from([
                    ("CLK".into(), clk),
                    ("D".into(), data),
                    ("ARST".into(), clear)
                ])
            );
            bit += 1;
        }
        carry = segment.outputs.get("QCO").copied();
        assert_eq!(carry.is_some(), index < 5);
    }
    assert_eq!(bit, 23);

    let lit = sites["lit"];
    let pad = sites["pad"];
    assert_eq!(lit.name, "lit");
    assert_eq!(pad.name, "pad");
    assert_eq!(lit.kind, "adff_high_0");
    assert_eq!(pad.kind, "adff_high_0_ce_high");
    for ff in [lit, pad] {
        assert_eq!(ff.inputs["CLK"], clk);
        assert_eq!(ff.inputs["ARST"], clear);
    }
    let toggle = sites["toggle"];
    let invert = sites["invert"];
    assert_eq!(toggle.kind, "truth:0110");
    assert_eq!(
        [toggle.inputs["I0"], toggle.inputs["I1"]],
        [lit.outputs["Q"], tick]
    );
    assert_eq!(lit.inputs["D"], toggle.outputs["O"]);
    assert_eq!(invert.kind, "truth:10");
    assert_eq!(invert.inputs["I0"], lit.outputs["Q"]);
    assert_eq!(pad.inputs["EN"], tick);
    assert_eq!(pad.inputs["D"], invert.outputs["O"]);
    assert_eq!(sites["led"].inputs["I"], pad.outputs["Q"]);
    sites
}

// Evaluate the actual connections in topological order. Count and both
// lamp registers start in the same cycle, after the two release edges.
fn next(sites: &BTreeMap<&str, &Cell>, image: &[u8], count: u32, lamp: bool) -> (u32, bool, bool) {
    let mut level = BTreeMap::new();
    for bit in 0..23 {
        let reg = sites[format!("reg{bit}").as_str()];
        level.insert(reg.outputs["Q"], count & (1 << bit) != 0);
    }
    level.insert(sites["lit"].outputs["Q"], lamp);
    for index in 0..6 {
        let segment = sites[format!("add{index}").as_str()];
        let mut carry = segment.inputs.get("CI").is_none_or(|net| level[net]);
        for lane in 0..if index == 0 { 3 } else { 4 } {
            let input = level[&segment.inputs[&format!("A{lane}")]];
            level.insert(segment.outputs[&format!("Q{lane}")], input ^ carry);
            carry &= input;
        }
        if let Some(&net) = segment.outputs.get("QCO") {
            level.insert(net, carry);
        }
    }
    let mut gate = |cell: &Cell| {
        let address = (0..cell.inputs.len()).fold(0, |row, i| {
            row | (usize::from(level[&cell.inputs[&format!("I{i}")]]) << i)
        });
        let bit = if cell.kind == "lut" {
            image[address / 8] >> (address % 8) & 1 != 0
        } else {
            cell.kind.strip_prefix("truth:").unwrap().as_bytes()[address] == b'1'
        };
        level.insert(cell.outputs["O"], bit);
    };
    for name in [
        "nibble", "ten", "middle", "eighteen", "upper", "bottom", "terminal", "toggle", "invert",
    ] {
        gate(sites[name]);
    }
    for (name, cell) in sites {
        if name.starts_with("clear") {
            gate(cell);
        }
    }
    let count = (0..23).fold(0, |word, bit| {
        let reg = sites[format!("reg{bit}").as_str()];
        word | (u32::from(level[&reg.inputs["D"]]) << bit)
    });
    let pad = sites["pad"];
    let led = if level[&pad.inputs["EN"]] {
        level[&pad.inputs["D"]]
    } else {
        lamp
    };
    (count, level[&sites["lit"].inputs["D"]], led)
}

#[test]
fn ten_clear_gates_and_both_lamps_share_one_terminal_on_the_same_edge() {
    let part = compile(PART).unwrap();
    for key in [3, 0, 2, 1] {
        let result = deliver(&part, SOURCE, key).unwrap();
        let sites = wiring(&part, &result, key, true);
        let terminal = 5_996_927 + key * 1024;
        let mask = (1 << 23) - 1;
        for count in [0, terminal - 1, terminal, terminal + 1, mask]
            .into_iter()
            .chain((0..23).map(|bit| terminal ^ (1 << bit)))
        {
            for lamp in [false, true] {
                let expected = if count == terminal {
                    (0, !lamp, !lamp)
                } else {
                    ((count + 1) & mask, lamp, lamp)
                };
                assert_eq!(
                    next(&sites, &result.image, count, lamp),
                    expected,
                    "KEY={key} count={count}"
                );
            }
        }
        assert_eq!(
            next(&sites, &[0, 0], terminal, false),
            (terminal + 1, false, false)
        );
    }
    // A legal LUT value is insufficient if it requires an eleventh clear path.
    let error =
        xumi::compile("divider.xum", SOURCE, &[("KEY".into(), 4u32.into())].into()).unwrap_err();
    assert_eq!(error.code, "E_CONSTRAINT");
    let unchecked = SOURCE.replace(" where KEY <= 3", "");
    let result = deliver(&part, &unchecked, 4).unwrap();
    let sites = wiring(&part, &result, 4, true);
    assert_eq!(
        next(&sites, &result.image, 6_001_023, false),
        (1 << 12, true, true)
    );

    let missing = PART
        .lines()
        .filter(|line| !line.contains(r#"name="ten""#))
        .collect::<Vec<_>>()
        .join("\n");
    assert!(deliver(&compile(&missing).unwrap(), SOURCE, 3).is_err());
    let restored = deliver(&part, SOURCE, 3).unwrap();
    let sites = wiring(&part, &restored, 3, true);
    assert_eq!(
        next(&sites, &restored.image, 5_999_999, true),
        (0, false, false)
    );
}

#[test]
fn ordinary_covers_can_still_cascade_tables_before_a_fixed_enable() {
    let part = compile(r#"
schema=2
part="cascade"
package="p5"
revision="1"
bits=8
recipe={order="lsb",crc="ccitt_false",frames=[{source=[0,1]}]}
wires=["a","b","c","en","x","y","out"]
resources=["a","b","c","en","x","y","mask","out"]
sites=[
  {name="a",mode="in",x=0,y=0,resources=["a"],pad="a",pins={p="a"}},
  {name="b",mode="in",x=0,y=1,resources=["b"],pad="b",pins={p="b"}},
  {name="c",mode="in",x=0,y=2,resources=["c"],pad="c",pins={p="c"}},
  {name="en",mode="in",x=0,y=3,resources=["en"],pad="en",pins={p="en"}},
  {name="x",mode="lut",base=0,x=1,y=0,resources=["x"],pins={a="a",b="b",p="x"}},
  {name="y",mode="lut",base=4,x=2,y=0,resources=["y"],pins={a="c",b="x",p="y"}},
  {name="mask",mode="and",x=3,y=0,resources=["mask"],pins={a="en",b="y",p="out"}},
  {name="out",mode="out",x=4,y=0,resources=["out"],pad="q",pins={p="out"}},
]
[modes]
in={role="input",output="p"}
out={role="output",input="p"}
lut={role="logic",inputs=["a","b"],output="p",nodes=[{name="f",op="table",address=["a","b"],start=0}],result="f"}
and={role="fixed",inputs=["a","b"],output="p",truth="0001"}
"#).unwrap();
    let source = "module cascade(in a:bit, in b:bit, in c:bit, in en:bit, out q:bit) {
        drive q = en & ((a ^ b) ^ c)
    }";
    let design = xumi::compile("cascade.xum", source, &Default::default()).unwrap();
    let pins: PinMap = ["a", "b", "c", "en", "q"]
        .map(|p| (p.into(), p.into()))
        .into();
    let result = Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(&part, &pins, 1, None)
    .unwrap();
    assert_eq!(result.image, [0x66]);
    let bits = result.image[0];
    for x in 0u8..16 {
        let ab = bits >> (x & 3) & 1;
        let abc = (bits >> 4) >> ((x >> 2 & 1) + 2 * ab) & 1;
        assert_eq!(
            abc & (x >> 3),
            u8::from(x >= 8 && (x & 7).count_ones() & 1 == 1)
        );
    }
}

#[test]
fn a_conditional_toggle_leaves_the_only_enable_for_the_output_register() {
    let part = compile(PART).unwrap();
    let conditional = SOURCE.replace("tick ^ lit", "tick ? !lit : lit");
    assert_ne!(conditional, SOURCE);
    let three = conditional
        .replace("out q: uint[23] @sys, ", "")
        .replace("drive q = count", "");
    assert!(!three.contains("out q:"));
    let reversed = three.replace(
        "reg lit: bit = 0\n        reg pad: bit = 0",
        "reg pad: bit = 0\n        reg lit: bit = 0",
    );
    assert_ne!(reversed, three);
    for (source, probes) in [(&conditional, true), (&three, false), (&reversed, false)] {
        for key in [3, 0, 2, 1, 3] {
            let result = deliver(&part, source, key).unwrap();
            let sites = wiring(&part, &result, key, probes);
            let terminal = 5_996_927 + key * 1024;
            for lamp in [false, true] {
                assert_eq!(
                    next(&sites, &result.image, terminal, lamp),
                    (0, !lamp, !lamp)
                );
                for bit in 0..23 {
                    let count = terminal ^ (1 << bit);
                    assert_eq!(
                        next(&sites, &result.image, count, lamp),
                        (count + 1, lamp, lamp)
                    );
                }
            }
        }
    }
    for update in [
        "tick ? !lit : lit",
        "!tick ? !lit : pad",
        "tick ? lit : pad",
    ] {
        let fault = three.replace("tick ? !lit : pad", update);
        assert_ne!(fault, three);
        assert!(deliver(&part, &fault, 3).is_err(), "{update}");
    }
    for (old, new) in [
        ("en=\"terminal\"", "en=\"lit\""),
        (
            "pin=\"en\",active_high=true",
            "pin=\"en\",active_high=false",
        ),
        ("a=\"lit\",p=\"pad_next\"", "a=\"terminal\",p=\"pad_next\""),
    ] {
        let device = PART.replace(old, new);
        assert_ne!(device, PART);
        assert!(
            deliver(&compile(&device).unwrap(), &three, 3).is_err(),
            "{new}"
        );
    }
    let restored = deliver(&part, &three, 3).unwrap();
    wiring(&part, &restored, 3, false);
}

#[test]
fn single_word_comparison_works_with_and_without_observation_pins() {
    let part = compile(PART).unwrap();
    let prefix = SOURCE.split_once("let nibble").unwrap().0;
    let suffix = SOURCE.split_once("let keep").unwrap().1;
    let source =
        format!("{prefix}let tick = count == (5_996_927 + KEY * 1024)\n        let keep{suffix}");
    let three = source
        .replace("out q: uint[23] @sys, ", "")
        .replace("drive q = count", "");
    for (text, probes) in [(&source, true), (&three, false)] {
        for key in [3, 0, 2, 1] {
            let terminal = 5_996_927 + key * 1024;
            let result = deliver(&part, text, key).unwrap();
            let sites = wiring(&part, &result, key, probes);
            for lamp in [false, true] {
                for count in [0, terminal - 1, terminal, terminal + 1, (1 << 23) - 1]
                    .into_iter()
                    .chain((0..23).map(|i| terminal ^ (1 << i)))
                {
                    let expected = if terminal == count {
                        (0, !lamp, !lamp)
                    } else {
                        ((count + 1) & ((1 << 23) - 1), lamp, lamp)
                    };
                    assert_eq!(next(&sites, &result.image, count, lamp), expected);
                }
            }
        }
    }
    for fault in [
        PART.replace(r#"truth="0000001000000000""#, r#"truth="0000010000000000""#),
        PART.replace(r#"a="q2",b="q3""#, r#"a="q3",b="q3""#),
    ] {
        assert_ne!(fault, PART);
        assert!(deliver(&compile(&fault).unwrap(), &three, 3).is_err());
    }
    let restored = deliver(&part, &three, 3).unwrap();
    let sites = wiring(&part, &restored, 3, false);
    assert_eq!(
        next(&sites, &restored.image, 5_999_999, false),
        (0, true, true)
    );
}
