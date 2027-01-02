//! The two carry paths are distinct physical resources. Neither may be
//! inferred from a sum pin or identified by a generated instance name.
use num_bigint::BigUint;
use serde_json::Value;
use xumi::fabric::{
    description::{compile, Description},
    pir::{incremental::Proposal, Delivery, Fabric, Synthesis},
    Cell, Circuit, PinMap,
};

const DEVICE: &str = include_str!("../experiments/stage187/adder/device.toml");
const FULL: &str = include_str!("../experiments/stage187/adder/full_sum.xum");
const WRAPPED: &str = include_str!("../experiments/stage187/adder/wrapped.xum");
const INCREMENT: &str = include_str!("../experiments/stage187/adder/increment.xum");
const PINS: &str = include_str!("../experiments/stage187/adder/pins.json");
const FIVE: &str = include_str!("../experiments/stage187/adder/wrapped.json");
const ONE: &str = include_str!("../experiments/stage187/adder/increment.json");

fn board(json: &str) -> PinMap {
    let source: Value = serde_json::from_str(json).unwrap();
    serde_json::from_value(source["pins"].clone()).unwrap()
}

fn deliver(part: &Description, source: &str, pins: &PinMap) -> Result<Delivery, String> {
    let design = xumi::compile("adder.xum", source, &Default::default()).unwrap();
    Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(part, pins, 1, None)
}

fn segment<'a>(circuit: &'a Circuit, kind: &str) -> &'a Cell {
    circuit
        .cells
        .iter()
        .find(|c| c.kind == kind)
        .unwrap_or_else(|| panic!("missing {kind}"))
}

fn port<'a>(circuit: &'a Circuit, name: &str, bit: usize) -> &'a Cell {
    let label = format!("{name}[{bit}]");
    circuit
        .cells
        .iter()
        .find(|c| c.name == label)
        .unwrap_or_else(|| panic!("missing {label}"))
}

#[test]
fn word_order_and_two_independently_routed_carries() {
    let part = compile(DEVICE).unwrap();
    for (source, pins, first, last, image) in [
        (FULL, PINS, "adder:2:ab:0:out", "adder:3:ab:in:out", 0x77),
        (WRAPPED, FIVE, "adder:2:ab:0:out", "adder:3:ab:in:sum", 0x27),
        (INCREMENT, ONE, "adder:2:a:1:out", "adder:3:a:in:out", 0x7b),
    ] {
        let result = deliver(&part, source, &board(pins)).unwrap();
        assert_eq!(result.image, [image]);
        let circuit = &result.circuit;
        let low = segment(circuit, first);
        let high = segment(circuit, last);
        assert!(!low.inputs.contains_key("CI"));
        assert_eq!(low.outputs["QCO"], high.inputs["CI"]);
        assert_eq!(result.layout.routes[&low.outputs["QCO"]], [(16, 0)]);
        for i in 0..5 {
            let (cell, j) = if i < 2 { (low, i) } else { (high, i - 2) };
            assert_eq!(
                cell.inputs[&format!("A{j}")],
                port(circuit, "a", i).outputs["O"]
            );
            let second = cell.inputs.get(&format!("B{j}")).copied();
            assert_eq!(
                second,
                (source != INCREMENT).then(|| port(circuit, "b", i).outputs["O"])
            );
            assert_eq!(
                cell.outputs[&format!("Q{j}")],
                port(circuit, "q", i).inputs["I"]
            );
        }
        if source == WRAPPED {
            assert!(!high.outputs.contains_key("QCO"));
        } else {
            assert_eq!(high.outputs["QCO"], port(circuit, "q", 5).inputs["I"]);
            assert_eq!(result.layout.routes[&high.outputs["QCO"]], [(18, 0)]);
        }
    }
}

#[test]
fn exchanging_operands_keeps_both_carries_and_their_directions() {
    let part = compile(DEVICE).unwrap();
    let pins = board(PINS);
    let swapped = FULL.replace("a +& b", "b +& a");
    let result = deliver(&part, &swapped, &pins).unwrap();
    assert_eq!(result.image, [0x77]);
    let check = |circuit: &Circuit| {
        part.device
            .configure(&part.graph, circuit, &pins, &result.layout)
    };
    check(&result.circuit).unwrap();
    for reverse in [false, true] {
        let mut broken = result.circuit.clone();
        let high = broken
            .cells
            .iter_mut()
            .find(|c| c.kind == "adder:3:ab:in:out")
            .unwrap();
        if reverse {
            let net = high.outputs.remove("QCO").unwrap();
            high.inputs.insert("QCO".into(), net);
        } else {
            // Keep the original route to CI. That route alone is not a
            // consumer and must not authorize encoding the broken circuit.
            high.inputs.remove("CI").unwrap();
        }
        let error = check(&broken).unwrap_err();
        assert!(error.contains("adder pins"), "{error}");
    }
}

#[test]
fn isolated_mode_declarations_reject_ambiguous_arithmetic() {
    // No site references this mode. A missing site pin cannot mask a
    // malformed declaration or cause a false positive for this test.
    let mode = r#"bad = {role="adder",a=["u","v"],b=["x","y"],sum=["t","s"],initial=false}"#;
    compile(&format!("{DEVICE}\n{mode}")).unwrap();
    for (from, to) in [
        (r#"["u","v"]"#, "[]"),
        (r#"["u","v"]"#, r#"["u","u"]"#),
        (r#"["x","y"]"#, r#"["x"]"#),
        (r#"["t","s"]"#, r#"["s"]"#),
        (",initial=false", ""),
        ("initial=false", r#"initial=false,carry_in="ci""#),
        ("initial=false", r#"carry_in="ci",carry_out="ci""#),
        ("initial=false", r#"carry_in="t""#),
    ] {
        let invalid = mode.replace(from, to);
        assert!(
            compile(&format!("{DEVICE}\n{invalid}")).is_err(),
            "{invalid}"
        );
    }
}

#[test]
fn sum_only_is_a_real_option_for_wrapping_but_not_for_widening() {
    let no_exit = DEVICE
        .lines()
        .filter(|line| !line.contains("pair_exit") && !line.contains("plus_exit"))
        .collect::<Vec<_>>()
        .join("\n");
    let part = compile(&no_exit).unwrap();
    assert!(deliver(&part, FULL, &board(PINS)).is_err());
    assert_eq!(deliver(&part, WRAPPED, &board(FIVE)).unwrap().image, [0x27]);

    let complete = compile(DEVICE).unwrap();
    let dead = FULL.replace("drive q", "let unused = b +& b\n    drive q");
    assert_eq!(
        deliver(&complete, &dead, &board(PINS)).unwrap().image,
        [0x77]
    );
    assert!(deliver(&complete, &WRAPPED.replace("+%", "-%"), &board(FIVE)).is_err());
    assert!(deliver(&complete, &INCREMENT.replace("+& 1", "+& 2"), &board(ONE)).is_err());
}

#[test]
fn neither_dead_wires_nor_shared_settings_can_fake_a_carry_path() {
    let pins = board(PINS);
    for (old, new) in [
        (r#"from="start",to="resume""#, r#"from="resume",to="start""#),
        (r#"to="resume",writes"#, r#"to="resume",invert=true,writes"#),
        (r#"to="resume",writes"#, r#"to="end",writes"#),
        (r#"to="s5",writes"#, r#"to="s5",invert=true,writes"#),
        (r#"f="s2",g="s3""#, r#"f="s3",g="s2""#),
        (r#"r="x2",p="x3""#, r#"r="x3",p="x2""#),
        (r#"resources=["top"]"#, r#"resources=["bottom"]"#),
        (
            "bit=1,value=true},{bit=2,value=true",
            "bit=1,value=true},{bit=2,value=false",
        ),
    ] {
        let changed = DEVICE.replace(old, new);
        assert_ne!(changed, DEVICE);
        let part = compile(&changed).unwrap();
        assert!(deliver(&part, FULL, &pins).is_err(), "{old} -> {new}");
    }
}

#[test]
fn changing_operands_invalidates_reuse_and_undo_restores_both_paths() {
    let part = compile(DEVICE).unwrap();
    let pins = board(PINS);
    let fabric = Fabric::from_description(&part).for_session();
    let make = |s: &str| xumi::compile("sum.xum", s, &Default::default()).unwrap();
    let design = make(FULL);
    let timing = Default::default();
    let view = Synthesis {
        design: &design,
        timing: &timing,
    };
    let mut result = view
        .run_indexed(&fabric, &part.bindings, &pins, 1, None, None)
        .unwrap();
    let saved = Proposal::capture(&fabric, &mut result).unwrap();
    // The board and external interface do not change; b is now unused.
    let edited = make(&FULL.replace("+& b", "+& 1"));
    let edit = Synthesis {
        design: &edited,
        timing: &timing,
    };
    assert!(saved
        .reconsider(&edit, &fabric, &part.bindings, &pins, None)
        .unwrap()
        .is_none());
    assert_eq!(edit.run(&part, &pins, 1, None).unwrap().image, [0x7b]);
    let (restored, work) = saved
        .reconsider(&view, &fabric, &part.bindings, &pins, None)
        .unwrap()
        .unwrap();
    assert_eq!(work["action"], "reuse");
    assert_eq!(work["reused_edges"], 2);
    assert_eq!(restored.image, result.image);
    assert_eq!(restored.circuit, result.circuit);
    assert_eq!(restored.layout.routes, result.layout.routes);
}

// A second device with 129 input bits, 130 output bits and a fixed
// inter-segment conductor. Neither segment has a B port.
fn long_chain() -> (Description, PinMap) {
    let mut pins = PinMap::new();
    let mut wires = vec![];
    let mut sites = vec![];
    for (port, mode, x, count) in [("a", "get", 0, 129), ("q", "put", 2, 130)] {
        for i in 0..count {
            let pad = format!("{port}{i}");
            sites.push(format!(r#"{{name="{pad}",mode="{mode}",x={x},y={i},pad="{pad}",resources=["{pad}"],pins={{p="{pad}"}}}}"#));
            pins.insert(format!("{port}[{i}]"), pad.clone());
            wires.push(pad);
        }
    }
    let mut resources = wires.clone();
    wires.push("link".into());
    let mut modes = vec![];
    for (i, offset, width, entry, exit) in [
        (0, 0, 64, "initial=true", "link"),
        (1, 64, 65, r#"carry_in="ci""#, "q129"),
    ] {
        let mut ports = vec![format!("co=\"{exit}\"")];
        if i == 1 {
            ports.push("ci=\"link\"".into());
        }
        let mut bus = |local, pad| {
            (0..width)
                .map(|k| {
                    ports.push(format!("{local}{k}=\"{pad}{}\"", k + offset));
                    format!("{local}{k}")
                })
                .collect::<Vec<_>>()
        };
        let a = bus("x", "a");
        let sum = bus("s", "q");
        resources.push(format!("unit{i}"));
        modes.push(format!(
            r#"unit{i} = {{role="adder",a={a:?},sum={sum:?},{entry},carry_out="co"}}"#
        ));
        let mapping = ports.join(",");
        sites.push(format!(r#"{{name="unit{i}",mode="unit{i}",x=1,y={i},resources=["unit{i}"],pins={{{mapping}}},writes=[{{bit={i},value=true}}]}}"#));
    }
    let text = format!(
        r#"schema = 2
part = "long"
package = "wide"
revision = "1"
bits = 8
recipe = {{order="lsb",crc="ccitt_false",frames=[{{source=[0,1]}}]}}
wires = {wires:?}
resources = {resources:?}
sites = [{}]
[modes]
get = {{role="input",output="p"}}
put = {{role="output",input="p"}}
{}
"#,
        sites.join(",\n"),
        modes.join("\n")
    );
    (compile(&text).unwrap(), pins)
}

#[test]
fn a_carry_crosses_bit_64_and_then_the_end_of_a_65_bit_segment() {
    let (part, pins) = long_chain();
    let wide = INCREMENT.replace("[5]", "[129]").replace("[6]", "[130]");
    let result = deliver(&part, &wide, &pins).unwrap();
    assert_eq!(result.image, [3]);
    let circuit = &result.circuit;
    let low = segment(circuit, "adder:64:a:1:out");
    let high = segment(circuit, "adder:65:a:in:out");
    assert_eq!(low.outputs["QCO"], high.inputs["CI"]);
    for n in 0usize..=129 {
        let expected = BigUint::from(1u32) << n;
        let input = &expected - 1u32;
        let mut levels = std::collections::BTreeMap::new();
        for bit in 0..129 {
            levels.insert(port(circuit, "a", bit).outputs["O"], input.bit(bit as u64));
        }
        // Replay the delivered pin connections one bit at a time.
        for (cell, width) in [(low, 64), (high, 65)] {
            let mut carry = cell.inputs.get("CI").is_none_or(|net| levels[net]);
            for i in 0..width {
                let x = levels[&cell.inputs[&format!("A{i}")]];
                levels.insert(cell.outputs[&format!("Q{i}")], x ^ carry);
                carry &= x;
            }
            levels.insert(cell.outputs["QCO"], carry);
        }
        let mut sum = BigUint::default();
        for bit in 0..130 {
            sum.set_bit(bit as u64, levels[&port(circuit, "q", bit).inputs["I"]]);
        }
        assert_eq!(sum, expected, "{n} trailing ones");
    }
}
