//! A forward edge is identified by its source and ordinal, not its endpoints.
use serde_json::json;
use sha2::{Digest, Sha256};
use xumi::fabric::{
    pnr::{place_route, place_route_indexed, Incoming},
    timing::analyze,
    Cell, Circuit, Device, Graph, Layout, PinMap,
};
use xumi::timing::TimingIr;

fn read(switches: &[u8]) -> Result<(Device, Graph), String> {
    use std::fmt::Write;
    let mut checksum = String::new();
    for byte in Sha256::digest(switches) {
        write!(checksum, "{byte:02x}").unwrap();
    }
    let metadata = json!({
        "schema":1,"switches_sha256":checksum,
        "part":"parallel","package":"pads","revision":"1",
        "lut_inputs":2,"wires":6,"bits":8,"ones":[],
        "sites":[
            {"name":"in","kind":"input","x":0,"y":0,"resources":[0],"pad":"A","pins":{"O":0}},
            {"name":"out","kind":"output","x":1,"y":0,"resources":[1],"pad":"B","pins":{"I":1}}
        ],
        "recipe":{"order":"msb","crc":"ccitt_false","frames":[{"source":[0,1]}]}
    });
    Device::read(metadata.to_string().as_bytes(), switches)
}

fn switches(swapped: bool) -> Vec<u8> {
    // Deliberately interleave rows, including two switches from 0 to 1.
    let mut records = [
        [3u32, 0, 1, 1, 9],
        [0, 1, if swapped { 67 } else { 23 }, 1, 1],
        [2, 1, 1, 1, 7],
        [0, 1, 0x80000001, 1, 0],
        [2, 0, 1, 1, 5],
        [4, 5, 1, 1, 11],
    ];
    if swapped {
        records.swap(1, 3);
    }
    records
        .into_iter()
        .flatten()
        .flat_map(u32::to_le_bytes)
        .collect()
}

fn circuit() -> (Circuit, PinMap) {
    let cells = vec![
        Cell {
            name: "a".into(),
            kind: "input".into(),
            outputs: [("O".into(), 7)].into(),
            ..Cell::default()
        },
        Cell {
            name: "y".into(),
            kind: "output".into(),
            inputs: [("I".into(), 7)].into(),
            ..Cell::default()
        },
    ];
    (
        Circuit { cells },
        [("a".into(), "A".into()), ("y".into(), "B".into())].into(),
    )
}

fn check_solution(device: &Device, graph: &Graph, id: usize, ps: u32) -> Layout {
    let (circuit, pins) = circuit();
    let incoming = Incoming::new(graph);
    let layout = place_route_indexed(&circuit, device, graph, &pins, 1, &incoming).unwrap();
    let legacy = place_route(&circuit, device, graph, &pins, 1).unwrap();
    assert_eq!(layout.sites, [0, 1]);
    assert_eq!(layout.routes[&7], [(0, id)]);
    assert_eq!(layout.routes, legacy.routes);
    let bits = device
        .configure_indexed(graph, &circuit, &pins, &layout, &incoming)
        .unwrap();
    assert_eq!(bits, [1, 0, 0, 0, 0, 0, 0, 0]);
    assert_eq!(
        bits,
        device.configure(graph, &circuit, &pins, &layout).unwrap()
    );
    let analysis = analyze(device, graph, &circuit, &layout, &TimingIr::default()).unwrap();
    assert_eq!(analysis["routes"][0]["delay_ps"], ps);
    layout
}

#[test]
fn reordered_parallel_switches_and_new_delay_require_a_new_index() {
    let (first, original) = read(&switches(false)).unwrap();
    let old = Incoming::new(&original);
    let layout = check_solution(&first, &original, 0, 23);
    let (device, graph) = read(&switches(true)).unwrap();
    let (circuit, pins) = circuit();
    for error in [
        place_route_indexed(&circuit, &device, &graph, &pins, 1, &old).unwrap_err(),
        device
            .configure_indexed(&graph, &circuit, &pins, &layout, &old)
            .unwrap_err(),
    ] {
        assert!(error.contains("different graph"), "{error}");
    }
    check_solution(&device, &graph, 1, 67);
    check_solution(&first, &original, 0, 23);
    let backwards: Vec<u8> = [1u32, 0, 23, 1, 1]
        .into_iter()
        .flat_map(u32::to_le_bytes)
        .collect();
    let (device, graph) = read(&backwards).unwrap();
    let index = Incoming::new(&graph);
    let err = place_route_indexed(&circuit, &device, &graph, &pins, 1, &index).unwrap_err();
    assert!(err.contains("no compatible path"), "{err}");
}

#[test]
fn inspect_all_incoming_switches_including_unowned_sources_and_driver_roots() {
    let (mut device, graph) = read(&switches(false)).unwrap();
    let (circuit, pins) = circuit();
    let layout = check_solution(&device, &graph, 0, 23);
    let incoming = Incoming::new(&graph);
    assert_eq!(incoming.len(), 6);
    assert_eq!(incoming.at(0), [(3, 0), (2, 1)]);
    assert_eq!(incoming.at(1), [(2, 0), (0, 1), (0, 0)]);
    assert_eq!(incoming.at(5), [(4, 0)]);
    assert!(incoming.at(2).is_empty());
    for (ones, first) in [
        (vec![3], "2 -> 1"),
        (vec![2], "2 -> 0"),
        (vec![4], "3 -> 0"),
        (vec![2, 3, 4], "2 -> 1"),
        (vec![2, 4], "2 -> 0"),
    ] {
        device.ones = ones;
        let error = device
            .configure_indexed(&graph, &circuit, &pins, &layout, &incoming)
            .unwrap_err();
        assert_eq!(error, format!("net 7: unintended switch {first}"));
        assert_eq!(
            error,
            device
                .configure(&graph, &circuit, &pins, &layout)
                .unwrap_err()
        );
    }
    device.ones.clear();
    let bits = device
        .configure_indexed(&graph, &circuit, &pins, &layout, &incoming)
        .unwrap();
    assert_eq!(bits, [1, 0, 0, 0, 0, 0, 0, 0]);
}

#[test]
fn size_discovery_preserves_first_binary_error_on_unreachable_switch() {
    let mut bytes = switches(false);
    let field = bytes.len() - 4;
    bytes[field] = 16;
    bytes.push(0);
    assert_eq!(
        read(&bytes).unwrap_err(),
        "switch 4 -> 5: bit 8 out of range"
    );
    bytes[field] = 11;
    assert_eq!(
        read(&bytes).unwrap_err(),
        "switches.bin: truncated switch header"
    );
    bytes.pop();
    read(&bytes).unwrap();
}

#[test]
fn standalone_configuration_accepts_omitted_empty_rows() {
    let (device, mut graph) = read(&switches(false)).unwrap();
    let (circuit, pins) = circuit();
    // As in a manually assembled single-net graph, only source 0 has edges.
    graph.edges.truncate(1);
    let layout = Layout {
        sites: vec![0, 1],
        routes: [(7, vec![(0, 0)])].into(),
    };
    assert_eq!(
        device.configure(&graph, &circuit, &pins, &layout).unwrap(),
        [1, 0, 0, 0, 0, 0, 0, 0]
    );

    // Routing requires the full graph and must reject a dimension mismatch
    // before trying to build adjacency for a missing row.
    graph.edges[0][1].to = 5;
    assert_eq!(
        place_route(&circuit, &device, &graph, &pins, 1).unwrap_err(),
        "routing graph and device wire counts differ"
    );
}
