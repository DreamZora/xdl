//! Hand-derived delays, not a second view of the native implementation graph.
use serde_json::{json, Value};
use xumi::fabric::{timing::analyze, Cell, Circuit, Device, Edge, Graph, Layout, Net, Site, Wire};
use xumi::timing::TimingIr;

struct Example {
    circuit: Circuit,
    device: Device,
    graph: Graph,
    layout: Layout,
}

impl Example {
    fn new() -> Self {
        let device = Device {
            schema: 1,
            part: "fixture".into(),
            package: "pins".into(),
            revision: "one".into(),
            lut_inputs: 2,
            wires: 0,
            bits: 8,
            ones: vec![],
            sites: vec![],
            switches_sha256: String::new(),
            recipe: serde_json::from_value(json!({"order":"msb","crc":"ccitt_false","frames":[]}))
                .unwrap(),
            timing: serde_json::from_value(json!({
                "source":"hand calculations in picoseconds",
                "cells":{
                    "clock":{"comb":{"PAD":{"O":10}}},
                    "input":{"comb":{"PAD":{"O":12}}},
                    "output":{"comb":{"I":{"PAD":23}}},
                    "dff":{"setup":{"D":10},"tcq":{"Q":50}},
                    "lut":{"comb":{"I0":{"O":70},"I1":{"O":110}}},
                    "ram_fall_256x16":{"setup":{"RE":10,"WE":17},"tcq":{"Q0":31}},
                    "ram_old_256x16":{"setup":{"WE":29},"tcq":{"Q0":31}}
                }
            }))
            .unwrap(),
        };
        Self {
            device,
            circuit: Circuit::default(),
            graph: Graph::default(),
            layout: Layout {
                sites: vec![],
                routes: Default::default(),
            },
        }
    }

    fn cell(
        &mut self,
        kind: &str,
        name: &str,
        inputs: &[(&str, Net, Wire)],
        outputs: &[(&str, Net, Wire)],
    ) {
        let mut cell = Cell {
            kind: kind.into(),
            name: name.into(),
            ..Cell::default()
        };
        let mut site = Site {
            kind: kind.into(),
            name: format!("physical_{name}"),
            ..Site::default()
        };
        for &(pin, net, w) in inputs {
            cell.inputs.insert(pin.into(), net);
            site.pins.insert(pin.into(), w);
        }
        for &(pin, net, w) in outputs {
            cell.outputs.insert(pin.into(), net);
            site.pins.insert(pin.into(), w);
            self.layout.routes.insert(net, vec![]);
        }
        self.layout.sites.push(self.device.sites.len());
        self.device.sites.push(site);
        self.circuit.cells.push(cell);
    }

    fn edge(&mut self, net: Net, from: Wire, to: Wire, ps: u32) {
        let len = usize::max(from as usize, to as usize) + 1;
        if self.graph.edges.len() < len {
            self.graph.edges.resize_with(len, Vec::new);
        }
        self.device.wires = self.graph.edges.len() as u32;
        let list = &mut self.graph.edges[from as usize];
        self.layout
            .routes
            .get_mut(&net)
            .unwrap()
            .push((from, list.len()));
        list.push(Edge {
            to,
            start: 0,
            count: 0,
            delay_ps: ps,
            invert: false,
        });
    }

    fn analyze(&self, ir: &TimingIr) -> Value {
        analyze(&self.device, &self.graph, &self.circuit, &self.layout, ir).unwrap()
    }

    fn transition() -> Self {
        let mut d = Self::new();
        d.cell("clock", "clk", &[], &[("O", 0, 0)]);
        d.cell("dff", "source", &[("CLK", 0, 1)], &[("Q", 1, 2)]);
        d.cell("lut", "logic", &[("I0", 1, 3)], &[("O", 2, 4)]);
        d.cell("dff", "end", &[("D", 2, 5), ("CLK", 0, 1)], &[("Q", 3, 6)]);
        d.edge(0, 0, 1, 180);
        d.edge(1, 2, 3, 30);
        d.edge(2, 4, 5, 40);
        d
    }
}

fn ir(period: u32) -> TimingIr {
    let circuit = "module simple(in clk: clock, in rst: bit, in d: bit, out q: bit) {
        sync rising(clk) reset high(rst) {
            reg bitq: bit = 0
            next bitq = d
            drive q = bitq
        }
    }";
    let timing = format!(
        "timing for simple {{
        clock clk = period({period}ps, rise=10ps, fall=100ps)
        input d relative falling(clk) min 0ps max 25ps
        output q relative rising(clk) min 0ps max 15ps
    }}"
    );
    xumi::compile_with_timing(
        "simple.xum",
        circuit,
        &Default::default(),
        &[("simple.xumt", &timing)],
    )
    .unwrap()
    .timing
}

fn path<'a>(analysis: &'a Value, to: usize, pin: &str) -> &'a Value {
    analysis["paths"]
        .as_array()
        .unwrap()
        .iter()
        .find(|row| row["to"] == to && row["to_pin"] == pin)
        .unwrap()
}

#[test]
fn ideal_clock_budget_and_shorter_period_expose_negative_slack() {
    let design = Example::transition();
    let report = design.analyze(&ir(250));
    let arrival = path(&report, 3, "D");
    assert_eq!(arrival["delay_ps"], 200);
    assert_eq!(arrival["slack_ps"], "50");
    assert_eq!(arrival["status"], "estimated");
    assert_eq!(path(&report, 3, "CLK")["delay_ps"], 190);
    assert_eq!(report["signoff"], "not_verified");
    assert_eq!(report["hold"], "not_run");
    let short = design.analyze(&ir(190));
    assert_eq!(path(&short, 3, "D")["slack_ps"], "-10");
    assert_eq!(short["coverage"]["negative_slack"], 1);
    let free = design.analyze(&TimingIr::default());
    assert_eq!(path(&free, 3, "D")["status"], "unconstrained");
    assert!(path(&free, 3, "D")["slack_ps"].is_null());
    assert_eq!(report, design.analyze(&ir(250)));
}

#[test]
fn missing_switch_or_cell_arc_is_not_a_zero_delay() {
    let mut design = Example::transition();
    let limits = ir(250);
    design.graph.edges[2][0].delay_ps = 0;
    let broken = design.analyze(&limits);
    assert_eq!(broken["coverage"]["missing_routes"], 1);
    let gap = broken["routes"]
        .as_array()
        .unwrap()
        .iter()
        .find(|v| v["delay_ps"].is_null())
        .unwrap();
    assert_eq!(gap["missing"], json!([[2, 0]]));
    assert_eq!(gap["from_pin"], "Q");
    assert_eq!(gap["to_pin"], "I0");
    assert_eq!(path(&broken, 3, "D")["status"], "missing_delay");
    assert!(path(&broken, 3, "D")["slack_ps"].is_null());
    design.graph.edges[2][0].delay_ps = 30;
    for kind in ["setup", "tcq", "comb"] {
        let model = design.device.timing.clone();
        match kind {
            "setup" => design
                .device
                .timing
                .cells
                .get_mut("dff")
                .unwrap()
                .setup
                .clear(),
            "tcq" => design
                .device
                .timing
                .cells
                .get_mut("dff")
                .unwrap()
                .tcq
                .clear(),
            _ => design
                .device
                .timing
                .cells
                .get_mut("lut")
                .unwrap()
                .comb
                .clear(),
        }
        let report = design.analyze(&limits);
        assert_eq!(path(&report, 3, "D")["status"], "missing_delay");
        assert!(report["arcs"]
            .as_array()
            .unwrap()
            .iter()
            .any(|v| v["kind"] == kind && v["delay_ps"].is_null()));
        design.device.timing = model;
    }
    assert_eq!(path(&design.analyze(&limits), 3, "D")["delay_ps"], 200);
}

#[test]
fn fanout_is_not_serial_and_a_gap_survives_reconvergence() {
    let mut design = Example::transition();
    let limits = ir(250);
    design.circuit.cells[2].inputs.insert("I1".into(), 1);
    design.device.sites[2].pins.insert("I1".into(), 8);
    design.edge(1, 3, 8, 25);
    let report = design.analyze(&limits);
    assert_eq!(path(&report, 3, "D")["delay_ps"], 265);
    design.graph.edges[3][0].delay_ps = 0;
    let partial = design.analyze(&limits);
    assert_eq!(partial["coverage"]["classes"]["same_clock"], 2);
    let rows = partial["paths"].as_array().unwrap();
    assert!(rows
        .iter()
        .any(|row| row["to_pin"] == "D" && row["delay_ps"] == 200));
    assert!(rows
        .iter()
        .any(|row| row["to_pin"] == "D" && row["delay_ps"].is_null()));
}

#[test]
fn primary_identity_and_actual_io_edges_determine_the_reference() {
    let mut design = Example::transition();
    design.cell("clock", "other", &[], &[("O", 4, 7)]);
    design.cell(
        "dff",
        "remote",
        &[("D", 2, 8), ("CLK", 4, 7)],
        &[("Q", 5, 9)],
    );
    design.cell("input", "d", &[], &[("O", 6, 10)]);
    design.cell("output", "q", &[("I", 3, 11)], &[]);
    design.circuit.cells[1].inputs.insert("D".into(), 6);
    design.device.sites[1].pins.insert("D".into(), 12);
    design.edge(2, 4, 8, 30);
    design.edge(3, 6, 11, 21);
    design.edge(6, 10, 12, 35);
    let mut limits = ir(250);
    let alt = ir(250).clocks.remove("clk").unwrap();
    limits.clocks.insert("other".into(), alt);
    let report = design.analyze(&limits);
    assert_eq!(path(&report, 5, "D")["class"], "cross_clock");
    assert!(path(&report, 5, "D")["budget_ps"].is_null());
    // Falling 100 -> rising 260 less the 25 ps external arrival.
    assert_eq!(path(&report, 1, "D")["budget_ps"], "135");
    assert_eq!(path(&report, 1, "D")["delay_ps"], 57);
    assert_eq!(path(&report, 7, "I")["budget_ps"], "235");
    assert_eq!(path(&report, 7, "I")["delay_ps"], 94);
}

#[test]
fn falling_ram_writes_use_the_high_pulse_and_only_matching_arcs() {
    let mut design = Example::transition();
    design.cell(
        "ram_fall_256x16",
        "ram",
        &[("RE", 1, 7), ("WE", 1, 8), ("RCLK", 0, 1), ("WCLK", 0, 1)],
        &[("Q0", 4, 9)],
    );
    design.edge(1, 2, 7, 10);
    design.edge(1, 2, 8, 30);
    let limits = ir(250);
    let report = design.analyze(&limits);
    assert_eq!(path(&report, 4, "RE")["budget_ps"], "250");
    assert_eq!(path(&report, 4, "WE")["budget_ps"], "90");
    assert_eq!(path(&report, 4, "WE")["slack_ps"], "-7");
    design
        .device
        .timing
        .cells
        .get_mut("ram_fall_256x16")
        .unwrap()
        .setup
        .remove("WE");
    let report = design.analyze(&limits);
    assert_eq!(path(&report, 4, "WE")["status"], "missing_delay");
    assert_eq!(path(&report, 4, "WE")["budget_ps"], "90");
    assert_eq!(path(&report, 4, "RE")["slack_ps"], "180");
}

/// All data steps are in net 1. Their global ordinals are 1..=n:
/// the clock uses the first ordinal, and its delay cannot be borrowed.
fn chain(delays: &[u32]) -> Example {
    let mut d = Example::new();
    d.cell("clock", "clk", &[], &[("O", 0, 0)]);
    d.cell("dff", "src", &[("CLK", 0, 1)], &[("Q", 1, 2)]);
    d.cell(
        "dff",
        "dst",
        &[("CLK", 0, 1), ("D", 1, delays.len() as u32 + 2)],
        &[],
    );
    d.edge(0, 0, 1, 33);
    for (index, &ps) in delays.iter().enumerate() {
        d.edge(1, index as u32 + 2, index as u32 + 3, ps);
    }
    d
}

#[test]
fn adjacent_ownership_is_per_sink_and_charged_exactly_once() {
    let limits = ir(250);
    let mut d = chain(&[0, 40, 35, 0]);
    d.cell("dff", "tap", &[("CLK", 0, 1), ("D", 1, 3)], &[]);
    let original = d.analyze(&limits);
    d.device.timing.composite.next.push((1, 1));
    d.device.timing.composite.previous.push((4, 1));
    let report = d.analyze(&limits);
    assert_eq!(path(&report, 2, "D")["delay_ps"], 135);
    assert_eq!(path(&report, 3, "D")["status"], "missing_delay");
    let wires = report["routes"].as_array().unwrap();
    let data = wires
        .iter()
        .find(|r| r["to"] == 2 && r["to_pin"] == "D")
        .unwrap();
    assert_eq!(data["covered"], json!([[[2, 0], [3, 0]], [[5, 0], [4, 0]]]));
    assert_eq!(report["coverage"]["covered_steps"], 2);
    d.device.timing.composite = Default::default();
    assert_eq!(d.analyze(&limits), original);
}

#[test]
fn zero_cycles_and_contested_owners_remain_missing() {
    for steps in [&[0, 0][..], &[0, 12, 0][..]] {
        let mut d = chain(steps);
        d.device.timing.composite.next.push((1, 1));
        d.device
            .timing
            .composite
            .previous
            .push((steps.len() as u32, 1));
        let report = d.analyze(&ir(250));
        let route = report["routes"]
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["to_pin"] == "D")
            .unwrap();
        assert_eq!(route["missing"].as_array().unwrap().len(), 2);
        assert_eq!(route["covered"], json!([]));
        assert!(path(&report, 2, "D")["slack_ps"].is_null());
    }
}

#[test]
fn malformed_composite_declarations_are_rejected_before_analysis() {
    let mut d = chain(&[0, 25]);
    for ranges in [
        json!({"next":[[1,0]]}),
        json!({"next":[[1,1],[1,1]]}),
        json!({"next":[[1,1]],"previous":[[1,1]]}),
        json!({"previous":[[1,4294967295u32]]}),
        json!({"next":[[2,1]]}),
    ] {
        d.device.timing.composite = serde_json::from_value(ranges).unwrap();
        assert!(analyze(&d.device, &d.graph, &d.circuit, &d.layout, &ir(250)).is_err());
    }
}
