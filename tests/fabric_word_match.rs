//! Sparse, non-contiguous wiring across the host word boundary. Only the
//! four specified bits can influence the editable truth table.
use num_bigint::BigUint;
use std::collections::HashMap;
use xumi::fabric::{
    description::compile,
    pir::{Delivery, Synthesis},
    PinMap,
};

const SCATTERED: [usize; 4] = [128, 0, 64, 31];

fn device() -> (String, PinMap) {
    let mut pins = PinMap::new();
    let mut wires = Vec::new();
    let mut sites = Vec::new();
    let mut level = Vec::new();
    for bit in 0..129 {
        let wire = format!("x{bit}");
        sites.push(format!(
            r#"{{name="{wire}",mode="input",pad="{wire}",x=0,y={bit},resources=["{wire}"],pins={{p="{wire}"}}}}"#
        ));
        pins.insert(format!("x[{bit}]"), wire.clone());
        if !SCATTERED.contains(&bit) {
            level.push(wire.clone());
        }
        wires.push(wire);
    }
    // 125 independent inputs, in three levels of fixed five-input gates.
    for x in 1..=3 {
        let mut next = Vec::new();
        let (groups, remainder) = level.as_chunks::<5>();
        assert!(remainder.is_empty(), "every bit must reach the next level");
        for (y, group) in groups.iter().enumerate() {
            let name = format!("f{x}_{y}");
            let mut inputs: Vec<_> = ["a", "b", "c", "d", "e"]
                .into_iter()
                .zip(group)
                .map(|(pin, wire)| format!(r#"{pin}="{wire}""#))
                .collect();
            inputs.push(format!(r#"p="{name}""#));
            let ports = inputs.join(",");
            sites.push(format!(
                r#"{{name="{name}",mode="all",x={x},y={y},resources=["{name}"],pins={{{ports}}}}}"#
            ));
            wires.push(name.clone());
            next.push(name);
        }
        level = next;
    }
    pins.insert("hit".into(), "hit".into());
    // The nearer source of the first address pin repeats another leaf.
    // Only the two-inversion path carries a positive copy of the high bit.
    let part = format!(
        r#"
schema=2
part="sparse"
package="p130"
revision="1"
bits=24
recipe={{order="lsb",crc="ccitt_false",frames=[{{source=[0,3]}}]}}
wires=[{names},"address","negative","test","hit"]
resources=[{names},"test","combine","hit"]
sites=[
{instances},
{{name="test",mode="editable",base=0,x=1,y=32,resources=["test"],pins={{a="address",b="x0",c="x64",d="x31",p="test"}}}},
{{name="combine",mode="combine",x=4,y=0,resources=["combine"],pins={{a="f3_0",b="test",p="hit"}}}},
{{name="hit",mode="output",pad="hit",x=5,y=0,resources=["hit"],pins={{p="hit"}}}},
]
switches=[
{{name="tempting",from="x31",to="address",writes=[{{bit=16,value=true}}]}},
{{name="first",from="x128",to="negative",invert=true,writes=[{{bit=17,value=true}}]}},
{{name="second",from="negative",to="address",invert=true,writes=[{{bit=18,value=true}}]}},
]
[modes]
input={{role="input",output="p"}}
output={{role="output",input="p"}}
editable={{role="logic",inputs=["a","b","c","d"],output="p",nodes=[{{name="f",op="table",address=["a","b","c","d"],start=0}}],result="f"}}
all={{role="fixed",inputs=["a","b","c","d","e"],output="p",truth="00000000000000000000000000000001"}}
combine={{role="fixed",inputs=["a","b"],output="p",truth="0001"}}
"#,
        names = wires
            .iter()
            .map(|w| format!(r#""{w}""#))
            .collect::<Vec<_>>()
            .join(","),
        instances = sites.join(",\n")
    );
    (part, pins)
}

fn run(part: &str, pins: &PinMap, key: &BigUint) -> Result<Delivery, String> {
    let part = compile(part).unwrap();
    let text = format!("module sparse(in x:uint[129], out hit:bit) {{ drive hit = x == {key} }}");
    let design = xumi::compile("sparse.xum", &text, &Default::default()).unwrap();
    Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(&part, pins, 1, None)
}

fn evaluate(result: &Delivery, word: &BigUint) -> bool {
    let mut values = HashMap::new();
    let mut output = None;
    for cell in &result.circuit.cells {
        if cell.kind == "output" {
            output = Some(cell.inputs["I"]);
            continue;
        }
        let value = if cell.kind == "input" {
            let bit = cell
                .name
                .strip_prefix("x[")
                .unwrap()
                .strip_suffix(']')
                .unwrap();
            word.bit(bit.parse().unwrap())
        } else {
            let row = (0..cell.inputs.len()).fold(0, |addr, i| {
                let net = cell.inputs[&format!("I{i}")];
                addr | (usize::from(values[&net]) << i)
            });
            if cell.kind == "lut" {
                result.image[row / 8] & (1 << (row % 8)) != 0
            } else {
                cell.kind.strip_prefix("truth:").unwrap().as_bytes()[row] == b'1'
            }
        };
        values.insert(cell.outputs["O"], value);
    }
    values[&output.unwrap()]
}

#[test]
fn the_high_bit_drives_the_low_address_of_a_noncontiguous_word_match() {
    let (part, pins) = device();
    let mut key = (BigUint::from(1u8) << 129usize) - 1u8;
    key.set_bit(0, false);
    key.set_bit(31, false);
    for (high, row) in [(true, 5), (false, 4), (true, 5)] {
        key.set_bit(128, high);
        let result = run(&part, &pins, &key).unwrap();
        assert_eq!(result.image, [1 << row, 0, 0b110]);
        let cells = &result.circuit.cells;
        assert_eq!(cells.len(), 129 + 31 + 3);
        let table = cells.iter().find(|c| c.kind == "lut").unwrap();
        for (i, bit) in SCATTERED.into_iter().enumerate() {
            let port = cells
                .iter()
                .find(|c| c.name == format!("x[{bit}]"))
                .unwrap();
            assert_eq!(table.inputs[&format!("I{i}")], port.outputs["O"]);
        }
        assert!(evaluate(&result, &key));
        for bit in 0..129 {
            let mut fault = key.clone();
            fault.set_bit(bit, !key.bit(bit));
            assert!(!evaluate(&result, &fault), "bit {bit}");
        }
    }
}
