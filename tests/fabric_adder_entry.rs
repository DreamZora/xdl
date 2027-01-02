//! An increment may need a separate inverter and a real data-to-carry path.
//! No segment here has an initial carry or a second operand.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::fabric::{
    description::{compile, Description},
    pir::{Delivery, Synthesis},
    PinMap,
};

fn fixture(widths: &[usize], wide: bool) -> (String, PinMap) {
    let width = 1 + widths.iter().sum::<usize>();
    let mut pins = PinMap::new();
    let mut wires = Vec::new();
    let mut sites = Vec::new();
    for (port, mode, x, count) in [
        ("a", "get", 0, width),
        ("q", "put", 2, width + usize::from(wide)),
    ] {
        for i in 0..count {
            let pad = format!("{port}{i}");
            sites.push(format!(
                r#"{{name="{pad}",mode="{mode}",pad="{pad}",x={x},y={i},resources=["{pad}"],pins={{p="{pad}"}}}}"#
            ));
            pins.insert(format!("{port}[{i}]"), pad.clone());
            wires.push(pad);
        }
    }

    let mut resources = wires.clone();
    resources.push("helper".into());
    wires.extend(["inv".to_owned(), "cin".to_owned()]);
    sites.push(r#"{name="helper",mode="invert",x=1,y=0,resources=["helper"],pins={i="inv",o="q0"},writes=[{bit=2,value=true}]}"#.into());
    let mut modes = Vec::new();
    let mut start = 1;
    let mut ci = "cin".to_owned();
    for (i, &size) in widths.iter().enumerate() {
        let mut ports = vec![format!(r#"ci="{ci}""#)];
        let mut bus = |prefix, wire| {
            (0..size)
                .map(|bit| {
                    ports.push(format!(r#"{prefix}{bit}="{wire}{}""#, start + bit));
                    format!("{prefix}{bit}")
                })
                .collect::<Vec<_>>()
        };
        let a = bus("x", "a");
        let sum = bus("s", "q");
        start += size;
        let exit = if start < width || wide {
            ci = if start == width {
                format!("q{width}")
            } else {
                let link = format!("link{i}");
                wires.push(link.clone());
                link
            };
            ports.push(format!(r#"co="{ci}""#));
            r#",carry_out="co""#
        } else {
            ""
        };
        modes.push(format!(
            r#"unit{i}={{role="adder",a={a:?},sum={sum:?},carry_in="ci"{exit}}}"#
        ));
        resources.push(format!("unit{i}"));
        sites.push(format!(
            r#"{{name="unit{i}",mode="unit{i}",x=1,y={},resources=["unit{i}"],pins={{{}}},writes=[{{bit={},value=true}}]}}"#,
            i + 1, ports.join(","), i + 3
        ));
    }
    let device = format!(
        r#"schema=2
part="chain"
package="split"
revision="1"
bits=16
recipe={{order="lsb",crc="ccitt_false",frames=[{{source=[0,2]}}]}}
wires={wires:?}
resources={resources:?}
sites=[{}]
switches=[
  {{name="low",from="a0",to="inv",writes=[{{bit=0,value=true}}]}},
  {{name="feed",from="a0",to="cin",writes=[{{bit=1,value=true}}]}},
]
[modes]
get={{role="input",output="p"}}
put={{role="output",input="p"}}
invert={{role="fixed",inputs=["i"],output="o",truth="10"}}
{}
"#,
        sites.join(",\n"),
        modes.join("\n")
    );
    (device, pins)
}

fn deliver(
    part: &Description,
    pins: &PinMap,
    width: usize,
    result: usize,
    expr: &str,
) -> Result<Delivery, String> {
    let source = format!(
        "module increment(in a:uint[{width}], out q:uint[{result}]) {{ drive q = {expr} }}"
    );
    let design = xumi::compile("increment.xum", &source, &Default::default()).unwrap();
    Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(part, pins, 1, None)
}

fn check_chain(widths: &[usize], wide: bool, expressions: &[&str]) {
    let (part, pins) = fixture(widths, wide);
    let width = 1 + widths.iter().sum::<usize>();
    let result = width + usize::from(wide);
    let desc = compile(&part).unwrap();
    for expr in expressions {
        let delivery = deliver(&desc, &pins, width, result, expr).unwrap();
        let active = (1u16 << (3 + widths.len())) - 1;
        assert_eq!(delivery.image, active.to_le_bytes());
        let cells = &delivery.circuit.cells;
        let placed: BTreeMap<_, _> = delivery
            .layout
            .sites
            .iter()
            .zip(cells)
            .map(|(&i, c)| (desc.device.sites[i].name.as_str(), c))
            .collect();
        assert_eq!(placed.len(), width + result + 1 + widths.len());
        let input = |i: usize| placed[format!("a{i}").as_str()].outputs["O"];
        let output = |i: usize| placed[format!("q{i}").as_str()].inputs["I"];
        let helper = placed["helper"];
        assert_eq!(helper.kind, "truth:10");
        assert_eq!(helper.inputs["I0"], input(0));
        assert_eq!(helper.outputs["O"], output(0));
        let mut path = delivery.layout.routes[&input(0)].clone();
        path.sort_unstable();
        assert_eq!(path, [(0, 0), (0, 1)]);
        for branch in 0..2 {
            let mut broken = delivery.layout.clone();
            broken.routes.get_mut(&input(0)).unwrap().remove(branch);
            let error = desc
                .device
                .configure(&desc.graph, &delivery.circuit, &pins, &broken)
                .unwrap_err();
            assert!(error.contains("disconnected or inverted sink"), "{error}");
        }

        let mut carry = Some(input(0));
        let mut bit = 1;
        for (i, &size) in widths.iter().enumerate() {
            let unit = placed[format!("unit{i}").as_str()];
            let exit = if bit + size < result { "out" } else { "sum" };
            assert_eq!(unit.kind, format!("adder:{size}:a:in:{exit}"));
            assert_eq!(unit.inputs.get("CI").copied(), carry);
            for j in 0..size {
                assert_eq!(unit.inputs[&format!("A{j}")], input(bit));
                assert_eq!(unit.outputs[&format!("Q{j}")], output(bit));
                bit += 1;
            }
            carry = unit.outputs.get("QCO").copied();
        }
        assert_eq!(carry, wide.then(|| output(width)));

        // Recompute each propagated carry from the delivered connections.
        // With n trailing ones the only set result bit must be n unless it wraps.
        for n in 0..=width {
            let mut level = BTreeMap::new();
            for i in 0..width {
                level.insert(input(i), i < n);
            }
            level.insert(helper.outputs["O"], !level[&helper.inputs["I0"]]);
            for (i, &size) in widths.iter().enumerate() {
                let unit = placed[format!("unit{i}").as_str()];
                let mut c = level[&unit.inputs["CI"]];
                for j in 0..size {
                    let a = level[&unit.inputs[&format!("A{j}")]];
                    level.insert(unit.outputs[&format!("Q{j}")], a ^ c);
                    c &= a;
                }
                if let Some(&exit) = unit.outputs.get("QCO") {
                    level.insert(exit, c);
                }
            }
            let mut sum = BigUint::default();
            for i in 0..result {
                sum.set_bit(i as u64, level[&output(i)]);
            }
            let expected = BigUint::from(u8::from(n < result)) << n;
            assert_eq!(sum, expected, "{expr}: {n} trailing ones");
        }
    }
}

#[test]
fn low_sum_and_entry_share_only_the_driver() {
    check_chain(&[2, 4, 4, 4, 4, 4], false, &["a +% 1", "1 +% a"]);
    check_chain(&[64, 65], true, &["a +& 1", "1 +& a"]);
}

#[test]
fn each_branch_and_the_final_exit_must_be_observable() {
    let (part, pins) = fixture(&[2, 4, 4, 4, 4, 4], false);
    for (before, after) in [
        (r#"from="a0",to="cin""#, r#"from="cin",to="a0""#),
        (r#"from="a0",to="inv""#, r#"from="inv",to="a0""#),
        (r#"to="cin",writes"#, r#"to="cin",invert=true,writes"#),
        (r#"to="inv",writes"#, r#"to="inv",invert=true,writes"#),
        (r#"s0="q1",s1="q2""#, r#"s0="q2",s1="q1""#),
        (r#"resources=["helper"]"#, r#"resources=["unit0"]"#),
    ] {
        let broken = part.replace(before, after);
        assert_ne!(broken, part);
        assert!(
            deliver(&compile(&broken).unwrap(), &pins, 23, 23, "a +% 1").is_err(),
            "{after}"
        );
    }
    let part = compile(&part).unwrap();
    for expr in ["a +% 2", "a -% 1", "a +% a"] {
        assert!(deliver(&part, &pins, 23, 23, expr).is_err(), "{expr}");
    }
    assert_eq!(
        deliver(&part, &pins, 23, 23, "a +% 1").unwrap().image,
        [0xff, 1]
    );

    let (full, pins) = fixture(&[64, 65], true);
    let (head, tail) = full.rsplit_once(r#",carry_out="co""#).unwrap();
    let missing = format!("{head}{tail}").replace(r#",co="q130""#, "");
    assert!(deliver(&compile(&missing).unwrap(), &pins, 130, 131, "1 +& a").is_err());
    assert_eq!(
        deliver(&compile(&full).unwrap(), &pins, 130, 131, "1 +& a")
            .unwrap()
            .image,
        [31, 0]
    );
}
