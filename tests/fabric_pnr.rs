//! These small fabrics have a unique legal answer, independent of traversal order.
use xumi::fabric::{
    pnr::place_route, Cell, Circuit, Device, Edge, Graph, Layout, Net, PinMap, Site, Wire, Write,
};

struct Case {
    circuit: Circuit,
    device: Device,
    graph: Graph,
    pins: PinMap,
}

impl Case {
    fn new(wires: u32) -> Self {
        Self {
            circuit: Circuit::default(),
            device: Device {
                schema: 1,
                switches_sha256: String::new(),
                timing: Default::default(),
                part: "mesh".into(),
                package: "pads".into(),
                revision: "1".into(),
                lut_inputs: 2,
                wires,
                bits: 8,
                ones: vec![],
                sites: vec![],
                recipe: serde_json::from_value(serde_json::json!({
                    "order":"msb", "crc":"ccitt_false",
                    "frames":[{"reset":true,"source":[0,1],"checksum":true}]
                }))
                .unwrap(),
            },
            graph: Graph {
                edges: vec![vec![]; wires as usize],
                writes: vec![],
            },
            pins: PinMap::new(),
        }
    }

    fn port(&mut self, name: &str, kind: &str, wire: Wire, net: Net) {
        let pad = format!("P{wire}");
        self.pins.insert(name.into(), pad.clone());
        let mut cell = Cell {
            name: name.into(),
            kind: kind.into(),
            ..Cell::default()
        };
        let pin = if matches!(kind, "input" | "clock") {
            cell.outputs.insert("O".into(), net);
            "O"
        } else {
            cell.inputs.insert("I".into(), net);
            "I"
        };
        self.circuit.cells.push(cell);
        self.device.sites.push(Site {
            name: pad.clone(),
            kind: kind.into(),
            x: wire as i32,
            resources: vec![wire],
            pad: Some(pad),
            pins: [(pin.into(), wire)].into(),
            ..Site::default()
        });
    }

    fn edge(&mut self, from: Wire, to: Wire, invert: bool, write: Write) {
        self.graph.edges[from as usize].push(Edge {
            to,
            start: self.graph.writes.len() as u32,
            count: 1,
            delay_ps: 100,
            invert,
        });
        self.graph.writes.push(write);
    }

    fn solve(&self, seed: u64) -> Result<Layout, String> {
        place_route(&self.circuit, &self.device, &self.graph, &self.pins, seed)
    }

    fn path(&self, layout: &Layout, net: Net, expected: &[(Wire, Wire)]) {
        let mut edges: Vec<_> = layout.routes[&net]
            .iter()
            .map(|&(from, index)| (from, self.graph.edges[from as usize][index].to))
            .collect();
        edges.sort_unstable();
        assert_eq!(edges, expected);
    }
}

#[test]
fn fanout_shares_a_trunk_and_preserves_polarity() {
    let mut c = Case::new(5);
    c.port("a", "input", 0, 0);
    c.port("y", "output", 2, 0);
    c.port("z", "output", 4, 0);
    c.edge(0, 1, false, 1);
    c.edge(1, 2, false, 3);
    c.edge(1, 4, true, 5);
    c.edge(1, 3, true, 7);
    c.edge(3, 4, true, 9);
    for seed in [1, 7, 41] {
        let layout = c.solve(seed).unwrap();
        c.path(&layout, 0, &[(0, 1), (1, 2), (1, 3), (3, 4)]);
        let again = c.solve(seed).unwrap();
        assert_eq!(layout.sites, again.sites);
        assert_eq!(layout.routes, again.routes);
    }
    c.graph.edges[3][0].invert = false;
    assert!(c.solve(1).is_err());
    c.graph.edges[3][0].invert = true;
    c.path(&c.solve(1).unwrap(), 0, &[(0, 1), (1, 2), (1, 3), (3, 4)]);
}

#[test]
fn competing_nets_cannot_share_a_conductor() {
    let mut c = Case::new(7);
    c.port("a", "input", 0, 0);
    c.port("b", "input", 1, 1);
    c.port("y", "output", 5, 0);
    c.port("z", "output", 6, 1);
    c.edge(0, 2, false, 1);
    c.edge(1, 2, false, 3);
    c.edge(2, 5, false, 5);
    c.edge(2, 6, false, 7);
    c.edge(0, 3, false, 9);
    c.edge(3, 4, false, 11);
    c.edge(4, 5, false, 13);
    let bypass = c.graph.edges[3].pop().unwrap();
    assert!(c.solve(1).is_err());
    c.graph.edges[3].push(bypass);
    for seed in [1, 7, 41] {
        let layout = c.solve(seed).unwrap();
        c.path(&layout, 0, &[(0, 3), (3, 4), (4, 5)]);
        c.path(&layout, 1, &[(1, 2), (2, 6)]);
    }
}

#[test]
fn switches_must_agree_with_sites_and_each_other() {
    let mut c = Case::new(3);
    c.port("a", "input", 0, 0);
    c.port("y", "output", 2, 0);
    c.device.sites[0].writes = vec![1];
    c.edge(0, 2, false, 0); // Direct switch conflicts with pad.
    c.edge(0, 1, false, 3);
    c.edge(1, 2, false, 5);
    let legal = c.graph.edges[1].pop().unwrap();
    assert!(c.solve(7).is_err());
    c.graph.edges[1].push(legal);
    c.graph.writes[2] = 2; // Two hops, opposite values for bit 1.
    assert!(c.solve(7).is_err());
    c.graph.writes[2] = 5;
    c.path(&c.solve(7).unwrap(), 0, &[(0, 1), (1, 2)]);
}

#[test]
fn constrained_ports_exclude_shared_logic_resources() {
    let mut c = Case::new(6);
    c.port("a", "input", 0, 0);
    c.port("b", "input", 1, 1);
    c.port("y", "output", 5, 2);
    c.circuit.cells.push(Cell {
        name: "xor".into(),
        kind: "lut".into(),
        inputs: [("I0".into(), 0), ("I1".into(), 1)].into(),
        outputs: [("O".into(), 2)].into(),
        params: vec![0, 1, 1, 0],
    });
    c.edge(0, 2, false, 9);
    c.edge(1, 3, false, 11);
    c.edge(4, 5, false, 13);
    assert!(c.solve(41).is_err()); // No LUT site.
    let site = Site {
        name: "shared".into(),
        kind: "lut".into(),
        x: 2,
        resources: vec![5], // Also claimed by y.
        pins: [("I0".into(), 2), ("I1".into(), 3), ("O".into(), 4)].into(),
        params: vec![vec![1], vec![3], vec![5], vec![7]],
        ..Site::default()
    };
    c.device.sites.push(site.clone());
    assert!(c.solve(41).is_err());
    c.device.sites.push(Site {
        name: "free".into(),
        resources: vec![4],
        ..site
    });
    c.pins.insert("a".into(), "P9".into());
    assert!(c.solve(41).is_err());
    c.pins.insert("a".into(), "P0".into());
    c.circuit.cells[2].inputs.insert("I".into(), 3);
    assert!(c.solve(41).is_err());
    c.circuit.cells[2].inputs.insert("I".into(), 2);
    let layout = c.solve(41).unwrap();
    assert_eq!(layout.sites, [0, 1, 2, 4]);
    c.path(&layout, 0, &[(0, 2)]);
    c.path(&layout, 1, &[(1, 3)]);
    c.path(&layout, 2, &[(4, 5)]);
}

#[test]
fn clock_reachability_distinguishes_polarity_from_distance() {
    let mut c = Case::new(6);
    c.port("clk", "clock", 0, 0);
    c.port("d", "input", 1, 1);
    c.port("q", "output", 5, 2);
    c.circuit.cells.push(Cell {
        name: "state".into(),
        kind: "dff".into(),
        inputs: [("CLK".into(), 0), ("D".into(), 1)].into(),
        outputs: [("Q".into(), 2)].into(),
        params: vec![],
    });
    c.edge(0, 2, true, 1);
    c.edge(1, 3, false, 3);
    c.edge(4, 5, false, 5);
    let mut site = Site {
        name: "near".into(),
        kind: "dff".into(),
        x: 2,
        resources: vec![3],
        pins: [("CLK".into(), 2), ("D".into(), 3), ("Q".into(), 4)].into(),
        ..Site::default()
    };
    c.device.sites.push(site.clone());
    assert!(c.solve(1).is_err());
    site.name = "far".into();
    site.x = 30;
    site.pins.insert("CLK".into(), 0);
    c.device.sites.push(site);
    let layout = c.solve(1).unwrap();
    assert_eq!(layout.sites, [0, 1, 2, 4]);
    c.path(&layout, 0, &[]);
}
