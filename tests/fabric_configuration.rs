//! A two-output graph: the unused selector must stay off even when the
//! router did not explicitly ask to drive its destination.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use xumi::fabric::pir::{Fabric, Mapping, Origin, Solver};
use xumi::fabric::{Cell, Circuit, Device, Layout, PinMap};

fn checksum(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut result = String::new();
    for byte in Sha256::digest(bytes) {
        write!(result, "{byte:02x}").unwrap();
    }
    result
}

fn description(switches: &[u8]) -> Value {
    json!({
        "schema":1,"switches_sha256":checksum(switches),"part":"crossbar","package":"p3","revision":"1",
        "lut_inputs":2,"wires":5,"bits":8,"ones":[5],
        "sites":[
            {"name":"in","kind":"input","x":0,"y":0,"resources":[1],"pad":"A","pins":{"O":0}},
            {"name":"out","kind":"output","x":1,"y":0,"resources":[2],"pad":"B","pins":{"I":1}},
            {"name":"other","kind":"input","x":0,"y":1,"resources":[3],"pad":"C","pins":{"O":2}}
        ],
        "recipe":{"order":"msb","crc":"ccitt_false","frames":[{"source":[0,1]}]}
    })
}

fn graph() -> Vec<u8> {
    // 0 -> 3 -> 1 has two inversions; 2 -> 1 shorts the output if bit 2 is set.
    [
        0u32, 3, 0x80000004, 1, 1, 3, 1, 0x80000003, 1, 3, 2, 1, 4, 1, 5,
    ]
    .into_iter()
    .flat_map(u32::to_le_bytes)
    .collect()
}

fn configure(data: Value, switches: &[u8]) -> Result<Vec<u8>, String> {
    let (device, graph) = Device::read(data.to_string().as_bytes(), switches)?;
    let input = |name: &str, net| Cell {
        name: name.into(),
        kind: "input".into(),
        outputs: [("O".into(), net)].into(),
        ..Cell::default()
    };
    let circuit = Circuit {
        cells: vec![
            input("d", 0),
            Cell {
                name: "q".into(),
                kind: "output".into(),
                inputs: [("I".into(), 0)].into(),
                ..Cell::default()
            },
            input("en", 1),
        ],
    };
    let layout = Layout {
        sites: vec![0, 1, 2],
        routes: [(0, vec![(3, 0), (0, 0)]), (1, vec![])].into(),
    };
    let pins = PinMap::from([
        ("d".into(), "A".into()),
        ("q".into(), "B".into()),
        ("en".into(), "C".into()),
    ]);
    // These independent proposals deliberately omit any switches set by
    // default and don't check the pad requirements. The checker must do so.
    struct Proposed(Layout);
    impl Solver for Proposed {
        fn propose(&self, _: &Mapping<'_>, _: u64) -> Result<Layout, String> {
            Ok(self.0.clone())
        }
    }
    let expected = device.configure(&graph, &circuit, &pins, &layout);
    let fabric = Fabric::new(&device, &graph);
    let problem = Mapping {
        fabric: &fabric,
        circuit: &circuit,
        pins: &pins,
    };
    let proposal = problem.solve(&Proposed(layout), 1)?;
    match proposal.verify() {
        Ok(config) => {
            let bits = expected?;
            assert_eq!(config.origin(0)?, [Origin::Switch { from: 0, index: 0 }]);
            assert_eq!(config.origin(5)?, [Origin::Default]);
            assert!(config.origin(8).is_err());
            let byte = bits.iter().fold(0u8, |value, bit| (value << 1) | bit);
            assert_eq!(config.encode()?, [byte]);
            Ok(bits)
        }
        Err(reason) => {
            assert_eq!(reason, expected.unwrap_err());
            Err(reason)
        }
    }
}

#[test]
fn final_configuration_includes_defaults_and_unrequested_switches() {
    let mut data = description(&graph());
    assert_eq!(
        configure(data.clone(), &graph()).unwrap(),
        [1, 1, 0, 0, 0, 1, 0, 0]
    );
    data["ones"] = json!([2, 5]);
    assert!(configure(data.clone(), &graph())
        .unwrap_err()
        .contains("unintended switch"));
    data["sites"][1]["writes"] = json!([4]);
    assert_eq!(configure(data.clone(), &graph()).unwrap()[2], 0);
    data["sites"][1]["writes"] = json!([0]);
    assert!(configure(data, &graph())
        .unwrap_err()
        .contains("conflicting"));
}

#[test]
fn malformed_unused_arcs_and_unknown_fields_fail_before_selection() {
    for end in 41..60 {
        assert!(Device::read(
            description(&graph()[..end]).to_string().as_bytes(),
            &graph()[..end]
        )
        .is_err());
    }
    let mut bytes = graph();
    bytes[56] = 16;
    assert!(configure(description(&bytes), &bytes)
        .unwrap_err()
        .contains("out of range"));
    let mut data = description(&graph());
    data["command"] = json!("external");
    assert!(configure(data, &graph())
        .unwrap_err()
        .contains("unknown field"));
    let text = description(&graph())
        .to_string()
        .replace("\"O\":0", "\"O\":1,\"O\":0");
    assert!(Device::read(text.as_bytes(), &graph())
        .unwrap_err()
        .contains("duplicate pin"));
}

#[test]
fn wrong_polarity_pad_or_shared_site_is_not_a_delivery() {
    let mut bytes = graph();
    bytes[11] = 0;
    assert!(configure(description(&bytes), &bytes)
        .unwrap_err()
        .contains("inverted"));
    let mut data = description(&graph());
    data["sites"][0]["pad"] = json!("C");
    assert!(configure(data.clone(), &graph())
        .unwrap_err()
        .contains("pad"));
    data["sites"][0]["pad"] = json!("A");
    data["sites"][1]["resources"] = json!([1]);
    assert!(configure(data, &graph()).unwrap_err().contains("resource"));
}

#[test]
fn field_validation_is_local_to_each_site_and_keeps_the_first_error() {
    let switches = graph();
    let mut data = description(&switches);
    data["bits"] = json!(65);
    data["sites"][0]["writes"] = json!([0, 0, 63, 64, 129]);
    data["sites"][1]["params"] = json!([[1, 62], [65, 128]]);
    data["sites"][2]["writes"] = json!([1, 62, 62]);
    data["sites"][2]["params"] = json!([[64], [129]]);
    let check = |input: &Value| Device::read(input.to_string().as_bytes(), &switches);
    check(&data).unwrap();

    for (field, writes, first) in [
        (
            "writes",
            json!([0, 0, 1, 63, 62]),
            "contradictory fixed bit 0",
        ),
        ("params", json!([[62], [1]]), "aliased parameter bit 31"),
        ("params", json!([[0]]), "aliased parameter bit 0"),
        ("params", json!([[64, 64]]), "aliased parameter bit 32"),
        ("params", json!([[128], [129]]), "aliased parameter bit 64"),
        (
            "params",
            json!([[62], [130]]),
            "wire or configuration address out of range",
        ),
    ] {
        let mut bad = data.clone();
        bad["sites"][2][field] = writes;
        assert_eq!(check(&bad).unwrap_err(), format!("other: {first}"));
        bad["switches_sha256"] = json!("stale");
        assert_eq!(
            check(&bad).unwrap_err(),
            "switches.bin: integrity mismatch with device.json"
        );
    }
    check(&data).unwrap();
}

#[test]
fn assignments_are_explicit_and_keep_request_order_across_word_boundaries() {
    let (mut device, graph) =
        Device::read(description(&graph()).to_string().as_bytes(), &graph()).unwrap();
    device.bits = 129;
    device.ones = vec![62, 63, 65, 128];
    device.sites.truncate(2);
    let mut circuit = Circuit::default();
    for (site, name) in device.sites.iter_mut().zip(["p", "n"]) {
        site.kind = "config".into();
        site.pad = None;
        circuit.cells.push(Cell {
            name: name.into(),
            kind: site.kind.clone(),
            ..Cell::default()
        });
    }
    let layout = Layout {
        sites: vec![0, 1],
        routes: Default::default(),
    };
    let pins = PinMap::new();
    let index = xumi::fabric::pnr::Incoming::new(&graph);
    let verify = |other: &[u32]| {
        let mut dev = device.clone();
        dev.sites[0].writes = vec![126, 129, 256]; // Clear 63 and 128, set 64.
        dev.sites[1].writes = other.to_vec();
        let result = dev.configure(&graph, &circuit, &pins, &layout);
        assert_eq!(
            dev.configure_indexed(&graph, &circuit, &pins, &layout, &index),
            result
        );
        result
    };
    let mut expected = vec![0; 129];
    for i in [62, 64, 65] {
        expected[i] = 1;
    }
    assert_eq!(verify(&[129, 126, 256]).unwrap(), expected);
    for (writes, addr) in [([257, 127], 128), ([127, 128], 63), ([128, 257], 64)] {
        assert_eq!(
            verify(&writes).unwrap_err(),
            format!("conflicting configuration writes at bit {addr}")
        );
    }
    assert_eq!(verify(&[126, 256, 129]).unwrap(), expected);
}
