//! Outgoing declarations deliberately list the higher-numbered path first.
use xumi::fabric::{
    description::compile,
    pir::{Fabric, Mapping, Negotiated, Solver},
    pnr::BranchRouter,
    Cell, Circuit, PinMap,
};

const PART: &str = r#"
schema = 2
part = "tied"
package = "two"
revision = "1"
wires = ["root", "lower", "higher", "l", "h", "sink"]
resources = ["src", "dst"]
bits = 8
[recipe]
order = "msb"
crc = "ccitt_false"
frames = [{source=[0,1]}]
[modes.read]
role = "input"
output = "drive"
[modes.write]
role = "output"
input = "sense"
[[sites]]
name="a"
mode="read"
x=0
y=0
resources=["src"]
pins={drive="root"}
pad="a"
[[sites]]
name="y"
mode="write"
x=1
y=0
resources=["dst"]
pins={sense="sink"}
pad="y"
[[switches]]
name="high"
from="root"
to="higher"
writes=[{bit=0,value=true}]
[[switches]]
name="low"
from="root"
to="lower"
writes=[{bit=1,value=true}]
[[switches]]
name="right"
from="higher"
to="h"
writes=[{bit=2,value=true}]
[[switches]]
name="left"
from="lower"
to="l"
writes=[{bit=3,value=true}]
[[switches]]
name="upper_exit"
from="h"
to="sink"
writes=[{bit=4,value=true}]
[[switches]]
name="lower_exit"
from="l"
to="sink"
writes=[{bit=5,value=true}]
"#;

fn run(solver: &impl Solver) {
    let pins = PinMap::from([("a".into(), "a".into()), ("y".into(), "y".into())]);
    let circuit = Circuit {
        cells: vec![
            Cell {
                name: "a".into(),
                kind: "input".into(),
                outputs: [("O".into(), 0)].into(),
                ..Cell::default()
            },
            Cell {
                name: "y".into(),
                kind: "output".into(),
                inputs: [("I".into(), 0)].into(),
                ..Cell::default()
            },
        ],
    };
    let (prefix, lower_exit) = PART
        .split_once("[[switches]]\nname=\"lower_exit\"")
        .unwrap();
    let (start, upper_exit) = prefix
        .split_once("[[switches]]\nname=\"upper_exit\"")
        .unwrap();
    for (low, high, expected) in [
        (true, true, Some(0x54)),
        (false, true, Some(0xa8)),
        (false, false, None),
        (true, true, Some(0x54)),
    ] {
        let mut data = start.to_owned();
        if high {
            data.push_str("[[switches]]\nname=\"upper_exit\"");
            data.push_str(upper_exit);
        }
        if low {
            data.push_str("[[switches]]\nname=\"lower_exit\"");
            data.push_str(lower_exit);
        }
        let desc = compile(&data).unwrap();
        let fabric = Fabric::from_description(&desc);
        for seed in [1, 7, 41] {
            let mapping = Mapping {
                circuit: &circuit,
                pins: &pins,
                fabric: &fabric,
            };
            let result = mapping.solve(solver, seed);
            if let Some(byte) = expected {
                assert_eq!(
                    result
                        .unwrap()
                        .verify_with(&desc.bindings, &Default::default())
                        .unwrap()
                        .encode()
                        .unwrap(),
                    [byte]
                );
            } else {
                let reason = result.err().expect("neither path can reach the sink");
                assert!(reason.contains("no compatible path"), "{reason}");
            }
        }
    }
}

#[test]
fn tied_three_hop_routes_use_state_order_reject_disconnection_and_recover() {
    run(&Negotiated);
    run(&BranchRouter { threads: 1 });
}
