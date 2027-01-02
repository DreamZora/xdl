//! Hand calculations in experiments/stage189/README.md. The physical pin
//! "CLK" below is a data input; the clock terminal is called "trigger".
use serde_json::{json, Value};
use xumi::fabric::{
    timing::{analyze, analyze_bound, objectives},
    Cell, Circuit, Device, Edge, Graph, Layout, Net, PinMap, Site, Wire,
};
use xumi::timing::TimingIr;

struct Fixture {
    device: Device,
    graph: Graph,
    circuit: Circuit,
    pins: PinMap,
    layout: Layout,
    bindings: Value,
}

fn constraints() -> TimingIr {
    let design = "module probe(in clk: clock, in d: bit, out q: bit) { drive q = d }";
    let budgets = "timing for probe {
        clock clk = period(200ps, rise=10ps, fall=90ps)
        input d relative rising(clk) min 2ps max 25ps
        output q relative falling(clk) min -5ps max 20ps
    }";
    xumi::compile_with_timing(
        "probe.xum",
        design,
        &Default::default(),
        &[("probe.xumt", budgets)],
    )
    .unwrap()
    .timing
}

impl Fixture {
    fn new() -> Self {
        let device = serde_json::from_value(json!({
            "schema":1,"part":"demo","package":"p","revision":"r","switches_sha256":"",
            "bits":8,"wires":16,"ones":[0],"sites":[],"lut_inputs":2,
            "recipe":{"order":"msb","crc":"ccitt_false","frames":[{"source":[0,1]}]},
            "timing":{"source":"ideal-reference-only","cells":{}}
        }))
        .unwrap();
        let bindings = json!({
            "schema":2,"modes":{
                "osc":{"kind":"clock","ports":{"O":"ref"},"timing":{"comb":{"PAD":{"O":12}}}},
                "register":{"kind":"dff","ports":{"D":"CLK","Q":"out","CLK":"trigger"},
                    "timing":{"setup":{"D":12},"tcq":{"Q":25}}},
                "invert":{"kind":"truth:10","ports":{"I0":"x","O":"y"},"timing":{"comb":{"I0":{"O":50}}}},
                "tied":{"kind":"truth:1","ports":{"O":"y"},"timing":{}},
                "receive":{"kind":"input","ports":{"O":"drive"},"timing":{"comb":{"PAD":{"O":12}}}},
                "send":{"kind":"output","ports":{"I":"sense"},"timing":{"comb":{"I":{"PAD":9}}}}
            },
            "sites":[], "switches":[],
            "scenarios":{"source":"independent fixture","pulse_scale_ps":10,"hold_scale_ps":5,
                "corners":{"slow":{"switches":{},"cells":{
                    "osc":{"comb":{"PAD":{"ref":[8,12]}}},
                    "register":{"tcq":{"out":[5,25]},"setup":{"CLK":12},"hold":{"CLK":5},"pulse":{"trigger":[20,30]}},
                    "invert":{"comb":{"x":{"y":[7,50]}}},
                    "receive":{"comb":{"PAD":{"drive":[5,12]}}},
                    "send":{"comb":{"sense":{"PAD":[4,9]}}}
                }}}
            }
        });
        Self {
            device,
            graph: Graph {
                edges: vec![vec![]; 16],
                writes: vec![],
            },
            circuit: Circuit::default(),
            pins: PinMap::new(),
            layout: Layout {
                sites: vec![],
                routes: Default::default(),
            },
            bindings,
        }
    }

    fn cell(
        &mut self,
        mode: &str,
        name: &str,
        inputs: &[(&str, Net, Wire)],
        outputs: &[(&str, Net, Wire)],
    ) {
        let kind = self.bindings["modes"][mode]["kind"].as_str().unwrap();
        let mut cell = Cell {
            name: name.into(),
            kind: kind.into(),
            ..Default::default()
        };
        let id = self.device.sites.len();
        let mut site = Site {
            name: format!("site{id}"),
            kind: kind.into(),
            resources: vec![id as u32],
            ..Default::default()
        };
        if matches!(kind, "input" | "output" | "clock") {
            self.pins.insert(name.into(), name.into());
            site.pad = Some(name.into());
        }
        for &(pin, net, wire) in inputs {
            cell.inputs.insert(pin.into(), net);
            site.pins.insert(pin.into(), wire);
        }
        for &(pin, net, wire) in outputs {
            cell.outputs.insert(pin.into(), net);
            site.pins.insert(pin.into(), wire);
            self.layout.routes.insert(net, vec![]);
        }
        self.circuit.cells.push(cell);
        self.device.sites.push(site);
        self.layout.sites.push(id);
        self.bindings["sites"]
            .as_array_mut()
            .unwrap()
            .push(json!({"mode":mode}));
    }

    fn route(&mut self, net: Net, from: Wire, to: Wire, name: &str, delay: [u32; 2]) {
        let edges = &mut self.graph.edges[from as usize];
        let index = edges.len();
        edges.push(Edge {
            to,
            start: 0,
            count: 0,
            delay_ps: delay[1],
            invert: false,
        });
        self.layout
            .routes
            .get_mut(&net)
            .unwrap()
            .push((from, index));
        self.bindings["switches"]
            .as_array_mut()
            .unwrap()
            .push(json!({
            "name":name,"from":from,"to":to,"index":index}));
        self.bindings["scenarios"]["corners"]["slow"]["switches"][name] = json!(delay);
    }

    fn sequential() -> Self {
        let mut d = Self::new();
        d.cell("osc", "clk", &[], &[("O", 0, 0)]);
        d.cell("tied", "one", &[], &[("O", 4, 9)]);
        d.cell(
            "register",
            "start",
            &[("CLK", 0, 1), ("D", 4, 9)],
            &[("Q", 1, 2)],
        );
        d.cell("invert", "logic", &[("I0", 1, 3)], &[("O", 2, 4)]);
        d.cell(
            "register",
            "end",
            &[("CLK", 0, 6), ("D", 2, 5)],
            &[("Q", 3, 7)],
        );
        d.route(0, 0, 1, "launch", [2, 6]);
        d.route(0, 0, 6, "capture", [6, 10]);
        d.route(1, 2, 3, "first", [4, 15]);
        d.route(2, 4, 5, "second", [3, 10]);
        d
    }

    fn falling_register(&mut self, index: usize) {
        self.device.schema = 2;
        let modes = &mut self.bindings["modes"];
        modes["negative"] = modes["register"].clone();
        modes["negative"]["kind"] = json!("dff_falling");
        let cells = &mut self.bindings["scenarios"]["corners"]["slow"]["cells"];
        cells["negative"] = cells["register"].clone();
        self.bindings["sites"][index]["mode"] = json!("negative");
        self.circuit.cells[index].kind = "dff_falling".into();
        self.device.sites[index].kind = "dff_falling".into();
    }

    fn merge_input(&mut self, net: Net, from: Wire, wire_ps: [u32; 2], arc_ps: [u32; 2]) {
        self.bindings["modes"]["merge"] = json!({
            "kind":"truth:0111","ports":{"I0":"x","I1":"z","O":"y"},"timing":{}
        });
        self.bindings["sites"][3]["mode"] = json!("merge");
        self.device.sites[3].kind = "truth:0111".into();
        self.device.sites[3].pins.insert("I1".into(), 8);
        self.circuit.cells[3].kind = "truth:0111".into();
        self.circuit.cells[3].inputs.insert("I1".into(), net);
        self.bindings["scenarios"]["corners"]["slow"]["cells"]["merge"] =
            json!({"comb":{"x":{"y":[7,50]},"z":{"y":arc_ps}}});
        self.route(net, from, 8, "shortcut", wire_ps);
    }

    fn run(&self, ir: &TimingIr) -> Result<Value, String> {
        self.device
            .configure(&self.graph, &self.circuit, &self.pins, &self.layout)?;
        analyze_bound(
            &self.device,
            &self.graph,
            &self.circuit,
            &self.layout,
            ir,
            &self.bindings,
        )
    }

    fn report(&self) -> Value {
        self.run(&constraints()).unwrap()
    }
}

fn row<'a>(report: &'a Value, corner: &str, endpoint: &str, check: &str) -> &'a Value {
    report["scenarios"]["corners"][corner]["checks"]
        .as_array()
        .unwrap()
        .iter()
        .find(|v| v["endpoint"] == endpoint && v["check"] == check)
        .unwrap()
}

#[test]
fn independent_min_max_and_pulse_checks_are_required_in_every_corner() {
    let mut design = Fixture::sequential();
    let slow = design.report();
    assert_eq!(slow["signoff"], "not_verified");
    assert_eq!(slow["scenarios"]["status"], "met");
    assert_eq!(row(&slow, "slow", "end", "setup")["slack_ps"], "84");
    assert_eq!(row(&slow, "slow", "end", "hold")["slack_ps"], "2");
    assert_eq!(row(&slow, "slow", "end", "setup")["path"]["skew_ps"], -4);
    for endpoint in ["start", "end"] {
        assert_eq!(row(&slow, "slow", endpoint, "pulse_high")["slack_ps"], "52");
        assert_eq!(row(&slow, "slow", endpoint, "pulse_low")["slack_ps"], "82");
    }
    let corners = &mut design.bindings["scenarios"]["corners"];
    corners["fast"] = corners["slow"].clone();
    corners["fast"]["cells"]["invert"]["comb"]["x"]["y"] = json!([4, 30]);
    let both = design.report();
    assert_eq!(both["scenarios"]["status"], "violated");
    assert_eq!(both["scenarios"]["negative_slack"], 1);
    assert_eq!(both["scenarios"]["worst_known"]["slack_ps"], "-1");
    assert_eq!(both["scenarios"]["worst_known"]["corner"], "fast");
    assert_eq!(row(&both, "fast", "end", "setup")["slack_ps"], "104");
    assert_eq!(row(&both, "fast", "end", "hold")["slack_ps"], "-1");
    let metrics = objectives(&both).unwrap();
    assert_eq!(metrics.required.len(), 12);
    assert_eq!(metrics.slacks.len(), 12);
    assert!(metrics.missing.is_empty());
    design.bindings["scenarios"]["corners"]
        .as_object_mut()
        .unwrap()
        .remove("fast");
    assert_eq!(design.report(), slow);
}

#[test]
fn removing_a_required_measurement_does_not_remove_the_target() {
    let mut design = Fixture::sequential();
    let original = design.report();
    for (pointer, key) in [
        ("/cells/register/hold", "CLK"),
        ("/cells/register/pulse", "trigger"),
        ("/switches", "capture"),
        ("/switches", "first"),
        ("/cells/osc/comb", "PAD"),
    ] {
        let corner = &mut design.bindings["scenarios"]["corners"]["slow"];
        let old = corner
            .pointer_mut(pointer)
            .unwrap()
            .as_object_mut()
            .unwrap()
            .remove(key)
            .unwrap();
        let partial = design.report();
        assert_eq!(partial["scenarios"]["status"], "incomplete");
        let metrics = objectives(&partial).unwrap();
        assert_eq!(metrics.required, objectives(&original).unwrap().required);
        assert!(!metrics.missing.is_empty());
        design.bindings["scenarios"]["corners"]["slow"]
            .pointer_mut(pointer)
            .unwrap()[key] = old;
        assert_eq!(design.report(), original);
    }
    design.bindings["scenarios"]["corners"]["slow"]["cells"]["register"]["setup"]["D"] = json!(12);
    assert!(design
        .run(&constraints())
        .unwrap_err()
        .contains("invalid D timing pin"));
}

#[test]
fn a_conditional_fall_does_not_suppress_the_default_rise() {
    let mut design = Fixture::sequential();
    let corner = &mut design.bindings["scenarios"]["corners"]["slow"];
    corner["clock_edges"] = json!([{"switch":"launch","bit":0,"value":true,
        "rising":false,"delay_ps":[12,16]}]);
    let active = design.report();
    assert_eq!(
        row(&active, "slow", "start", "pulse_high")["slack_ps"],
        "62"
    );
    assert_eq!(row(&active, "slow", "start", "pulse_low")["slack_ps"], "72");
    assert_eq!(row(&active, "slow", "end", "setup")["slack_ps"], "84");
    design.device.ones.clear();
    assert_eq!(
        row(&design.report(), "slow", "start", "pulse_high")["slack_ps"],
        "52"
    );
    design.device.ones.push(0);
    design.bindings["scenarios"]["corners"]["slow"]["switches"]
        .as_object_mut()
        .unwrap()
        .remove("launch");
    let partial = design.report();
    assert_eq!(partial["scenarios"]["status"], "incomplete");
    assert!(row(&partial, "slow", "end", "setup")["slack_ps"].is_null());
}

#[test]
fn opposite_register_edges_use_the_high_or_low_phase_not_half_the_period() {
    // Rise at 10 ps, fall at 90 ps. Setup uses the next capture; hold uses
    // the previous one. The full-period margins are +84 ps and +2 ps.
    for (falling, rise, gap, setup, hold) in
        [(4, true, "80", "-36", "122"), (2, false, "120", "4", "82")]
    {
        let mut design = Fixture::sequential();
        design.falling_register(falling);
        let report = design.report();
        let path = report["paths"]
            .as_array()
            .unwrap()
            .iter()
            .find(|p| p["class"] == "same_clock")
            .unwrap();
        assert_eq!(path["budget_ps"], gap);
        assert_eq!(path["delay_ps"], 112);
        let latest = row(&report, "slow", "end", "setup");
        assert_eq!(latest["launch_rising"], rise);
        assert_eq!(latest["capture_rising"], !rise);
        assert_eq!(latest["reference_ps"], gap);
        assert_eq!(latest["slack_ps"], setup);
        assert_eq!(row(&report, "slow", "end", "hold")["slack_ps"], hold);
    }
}

#[test]
fn reconverging_launch_edges_keep_both_targets_and_their_own_clock_delays() {
    let mut design = Fixture::sequential();
    // Share a clock conductor and equal data delays. Only the sampling
    // transition distinguishes the two arrivals at the same D terminal.
    design.cell(
        "register",
        "other",
        &[("CLK", 0, 1), ("D", 4, 9)],
        &[("Q", 5, 10)],
    );
    design.falling_register(5);
    design.merge_input(5, 10, [4, 15], [7, 50]);
    let corner = &mut design.bindings["scenarios"]["corners"]["slow"];
    corner["clock_edges"] = json!([{"switch":"launch","bit":0,"value":true,
        "rising":false,"delay_ps":[12,16]}]);
    let active = design.report();
    let checks = &active["scenarios"]["corners"]["slow"]["checks"];
    let metrics = objectives(&active).unwrap();
    // The falling insertion is 10 ps later for both bounds. That turns
    // setup +4 into -6 ps and hold +82 into +92 ps, not a data-path change.
    for (rise, check, insertion, slack) in [
        (true, "setup", 18, "84"),
        (true, "hold", 10, "2"),
        (false, "setup", 28, "-6"),
        (false, "hold", 20, "92"),
    ] {
        let target = json!(["slow", "clk", "end", "D", check, rise, true]).to_string();
        let item = checks
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["target"] == target)
            .unwrap();
        assert_eq!(item["path"]["launch_ps"], insertion);
        assert_eq!(metrics.slacks[&target].to_string(), slack);
    }
    assert_eq!(active["coverage"]["classes"]["same_clock"], 2);
    assert_eq!(active["scenarios"]["negative_slack"], 1);
    let saved = design.bindings["scenarios"]["corners"]["slow"]["switches"]
        .as_object_mut()
        .unwrap()
        .remove("launch")
        .unwrap();
    let partial = design.report();
    let gaps = objectives(&partial).unwrap();
    assert_eq!(gaps.required, metrics.required);
    for item in partial["scenarios"]["corners"]["slow"]["checks"]
        .as_array()
        .unwrap()
    {
        if item["endpoint"] == "end" && item["pin"] == "D" {
            assert_eq!(
                item["slack_ps"].is_null(),
                item["launch_rising"].as_bool().unwrap()
            );
        }
    }
    design.bindings["scenarios"]["corners"]["slow"]["switches"]["launch"] = saved;
    assert_eq!(design.report(), active);
}

#[test]
fn io_uses_real_reference_edges_and_the_previous_hold_edge() {
    let mut design = Fixture::new();
    design.cell("receive", "d", &[], &[("O", 0, 0)]);
    design.cell("send", "q", &[("I", 0, 1)], &[]);
    design.route(0, 0, 1, "io", [6, 17]);
    let report = design.report();
    let setup = row(&report, "slow", "q", "setup");
    assert_eq!(setup["reference_ps"], "80");
    assert_eq!(setup["slack_ps"], "-3");
    assert_eq!(row(&report, "slow", "q", "hold")["slack_ps"], "132");
    let mut ir = constraints();
    let second = constraints().clocks.remove("clk").unwrap();
    ir.clocks.insert("other".into(), second);
    ir.io.get_mut("q").unwrap().clock = "other".into();
    let unrelated = design.run(&ir).unwrap();
    assert_eq!(unrelated["scenarios"]["status"], "incomplete");
    assert!(row(&unrelated, "slow", "q", "setup")["slack_ps"].is_null());
    ir.io.remove("q");
    assert!(!objectives(&design.run(&ir).unwrap())
        .unwrap()
        .missing
        .is_empty());
}

#[test]
fn a_constant_output_is_not_a_missing_dynamic_model() {
    let mut design = Fixture::new();
    design.cell("tied", "one", &[], &[("O", 0, 0)]);
    design.cell("send", "q", &[("I", 0, 0)], &[]);
    let result = design.run(&TimingIr::default()).unwrap();
    assert_eq!(result["scenarios"]["status"], "not_applicable");
    let empty = objectives(&result).unwrap();
    assert!(empty.required.is_empty() && empty.slacks.is_empty() && empty.missing.is_empty());
    let mut dynamic = Fixture::sequential();
    dynamic.bindings = Value::Null;
    let legacy = dynamic.report();
    assert_eq!(
        legacy,
        analyze(
            &dynamic.device,
            &dynamic.graph,
            &dynamic.circuit,
            &dynamic.layout,
            &constraints()
        )
        .unwrap()
    );
    assert!(!objectives(&legacy).unwrap().missing.is_empty());
}

#[test]
fn parallel_switch_names_and_actual_site_modes_survive_reordering() {
    let mut design = Fixture::sequential();
    let exact = design.report();
    design.route(1, 2, 3, "parallel", [4, 35]);
    design.graph.writes = vec![4, 5];
    for (index, edge) in design.graph.edges[2].iter_mut().enumerate() {
        edge.start = index as u32;
        edge.count = 1;
    }
    design.layout.routes.insert(1, vec![(2, 1)]);
    let alternative = design.report();
    assert_eq!(row(&alternative, "slow", "end", "setup")["slack_ps"], "64");
    assert_eq!(
        objectives(&alternative).unwrap().required,
        objectives(&exact).unwrap().required
    );
    design.graph.edges[2].swap(0, 1);
    design.layout.routes.insert(1, vec![(2, 0)]);
    design.bindings["switches"][2]["index"] = json!(1);
    design.bindings["switches"][4]["index"] = json!(0);
    assert_eq!(design.report(), alternative);
    let modes = &mut design.bindings["modes"];
    modes["other"] = modes["invert"].clone();
    modes["other"]["timing"]["comb"]["I0"]["O"] = json!(30);
    design.bindings["scenarios"]["corners"]["slow"]["cells"]["other"] =
        json!({"comb":{"x":{"y":[7,30]}}});
    design.bindings["sites"][3]["mode"] = json!("other");
    let moved = design.report();
    assert_eq!(row(&moved, "slow", "end", "setup")["slack_ps"], "84");
    let arc = moved["arcs"]
        .as_array()
        .unwrap()
        .iter()
        .find(|a| a["cell"] == 3)
        .unwrap();
    assert_eq!(arc["delay_ps"], 30);
}

#[test]
fn earliest_and_latest_may_follow_different_branches() {
    let mut design = Fixture::sequential();
    design.merge_input(1, 2, [2, 4], [3, 10]);
    let combined = design.report();
    assert_eq!(row(&combined, "slow", "end", "setup")["slack_ps"], "84");
    assert_eq!(row(&combined, "slow", "end", "hold")["slack_ps"], "-4");
    design.bindings["scenarios"]["corners"]["slow"]["switches"]
        .as_object_mut()
        .unwrap()
        .remove("shortcut");
    let incomplete = design.report();
    assert_eq!(incomplete["scenarios"]["status"], "incomplete");
    let metrics = objectives(&incomplete).unwrap();
    assert_eq!(metrics.required.len(), 6);
    assert_eq!(metrics.slacks.len(), 6);
    assert_eq!(metrics.missing.len(), 2);
}

#[test]
fn asynchronous_release_is_not_a_data_setup_arc() {
    let mut design = Fixture::sequential();
    design.cell("receive", "rst", &[], &[("O", 5, 11)]);
    let modes = &mut design.bindings["modes"];
    modes["reset"] = modes["register"].clone();
    modes["reset"]["ports"]["ARST"] = json!("clear");
    design.bindings["sites"][4]["mode"] = json!("reset");
    design.device.sites[4].pins.insert("ARST".into(), 12);
    design.circuit.cells[4].inputs.insert("ARST".into(), 5);
    let cells = &mut design.bindings["scenarios"]["corners"]["slow"]["cells"];
    cells["reset"] = cells["register"].clone();
    cells["reset"]["recovery"] = json!({"clear":11});
    cells["reset"]["removal"] = json!({"clear":4});
    design.route(5, 11, 12, "reset_arrival", [6, 17]);
    design.bindings["clock_plan"] =
        json!({"releases":{"rst":{"clock":"clk","rising":true,"min_ps":10,"max_ps":30}}});
    // Reset polarity chooses the physical release transition, not the
    // capture edge. The release budget always starts on the rising edge.
    design.device.schema = 2;
    for (kind, release_rise, capture_rise, recover, remove, setup) in [
        ("adff_high_0_falling", false, false, "24", "115", "-36"),
        ("adff_low_1_falling", true, false, "24", "115", "-36"),
        ("adff_high_0", false, true, "144", "-5", "84"),
        ("adff_low_1", true, true, "144", "-5", "84"),
    ] {
        design.bindings["modes"]["reset"]["kind"] = json!(kind);
        design.device.sites[4].kind = kind.into();
        design.circuit.cells[4].kind = kind.into();
        let report = design.report();
        let recovery = row(&report, "slow", "end", "recovery");
        assert_eq!(recovery["slack_ps"], recover);
        assert_eq!(recovery["path"]["release_rising"], release_rise);
        assert_eq!(recovery["capture_rising"], capture_rise);
        assert_eq!(row(&report, "slow", "end", "removal")["slack_ps"], remove);
        assert_eq!(row(&report, "slow", "end", "setup")["slack_ps"], setup);
    }
    let removal = &mut design.bindings["scenarios"]["corners"]["slow"]["cells"]["reset"]["removal"];
    *removal = json!({});
    assert!(row(&design.report(), "slow", "end", "removal")["slack_ps"].is_null());
    design.bindings["clock_plan"] = Value::Null;
    assert!(row(&design.report(), "slow", "end", "recovery")["slack_ps"].is_null());
}

#[test]
fn a_sampled_table_uses_the_falling_branch_for_both_capture_and_launch() {
    let mut d = Fixture::new();
    d.device.schema = 2;
    d.bindings["modes"]["sample"] = json!({"kind":"registered_table_falling",
        "ports":{"I0":"address","CLK":"capture","Q":"result"},"timing":{}});
    let corner = &mut d.bindings["scenarios"]["corners"]["slow"];
    corner["cells"]["sample"] = json!({"setup":{"address":12},"hold":{"address":5},
        "tcq":{"result":[5,25]},"pulse":{"capture":[20,30]}});
    corner["clock_edges"] = json!([{"switch":"branch","bit":0,"value":true,
        "rising":false,"delay_ps":[12,16]}]);
    d.cell("osc", "clk", &[], &[("O", 0, 0)]);
    d.cell("receive", "d", &[], &[("O", 1, 2)]);
    d.cell(
        "sample",
        "held",
        &[("CLK", 0, 1), ("I0", 1, 2)],
        &[("Q", 2, 3)],
    );
    d.circuit.cells[2].params = vec![0, 1];
    d.device.sites[2].params = vec![vec![3], vec![5]];
    d.cell("send", "q", &[("I", 2, 3)], &[]);
    d.route(0, 0, 1, "branch", [2, 6]);
    let report = d.report();
    // Input: 80 + 20 - (25 + 12 + 12), 120 + 2 + 5 - 5 - 28.
    // Output: 200 - (28 + 25 + 9 + 20), 20 + 5 + 4 - 5.
    for (name, pin, setup, hold) in [("held", "I0", "51", "94"), ("q", "I", "118", "24")] {
        let late = row(&report, "slow", name, "setup");
        assert_eq!(late["pin"], pin);
        assert_eq!(late["slack_ps"], setup);
        assert_eq!(row(&report, "slow", name, "hold")["slack_ps"], hold);
    }
}

#[test]
fn packed_table_inputs_and_tree_leaves_retain_their_own_arcs() {
    let mut design = Fixture::sequential();
    for (id, kind) in [(3, "table_tree:2,2"), (4, "registered_table")] {
        design.device.sites[id].kind = kind.into();
        design.circuit.cells[id].kind = kind.into();
    }
    let register = &mut design.circuit.cells[4];
    register.inputs.remove("D");
    register.inputs.insert("I0".into(), 2);
    register.inputs.insert("I1".into(), 1);
    let site = &mut design.device.sites[4];
    site.pins.remove("D");
    site.pins.insert("I0".into(), 5);
    site.pins.insert("I1".into(), 8);
    design.route(1, 2, 8, "direct", [3, 6]);
    design.device.timing.cells = serde_json::from_value(json!({
        "dff":{"tcq":{"Q":25}},
        "table_tree:2,2":{"comb":{"I0":{"O":50}}},
        "registered_table":{"setup":{"I0":12,"I1":30}}
    }))
    .unwrap();
    design.bindings = Value::Null;
    let report = design.report();
    let paths = report["paths"].as_array().unwrap();
    let arrival = |pin: &str| {
        paths
            .iter()
            .find(|p| p["to"] == 4 && p["to_pin"] == pin)
            .unwrap()
    };
    assert_eq!(arrival("I0")["delay_ps"], 112);
    assert_eq!(arrival("I1")["delay_ps"], 61);
    assert_eq!(report["hold"], "not_run");
}

fn controller() -> (Fixture, TimingIr) {
    let mut design = Fixture::sequential();
    design.device.sites.push(Site {
        name: "alternative".into(),
        kind: "clock".into(),
        pad: Some("alt".into()),
        resources: vec![9],
        pins: [("O".into(), 12)].into(),
        ..Default::default()
    });
    design.bindings["sites"]
        .as_array_mut()
        .unwrap()
        .push(json!({"mode":"osc"}));
    design.bindings["regions"] = json!(["west", "east"]);
    for index in [2, 4] {
        design.bindings["sites"][index]["region"] = json!("east");
    }
    design.bindings["scenarios"]["network"] = json!({
        "banks":{"clk":"a","alt":"a"},
        "tracks":{"horizontal":{"switches":["launch","capture"],"scope":"regional",
            "regions":["east"],"banks":["a"],"sinks":["register"],"capacity":1}},
        "controllers":{"unit":{
            "sources":["clk","alt"],"same_bank":true,"dynamic":true,"gated":true,"min_reset_ps":10000,
            "outputs":{"launch":{"divide":10,"rise":[0,1],"fall":[1,2]},
                "capture":{"divide":10,"rise":[0,1],"fall":[1,2]}},
            "pll":{"input_divide":1,"multiply":10,"input_range":[1,128],"multiply_range":[1,128],
                "divide_range":[1,128],"reference_hz":[10000000,400000000],
                "pfd_hz":[10000000,400000000],"vco_hz":[800000000,1600000000],
                "output_hz":[4000000,400000000],"feedback":{"tap":"capture"},"loss":"clear"}
        }}
    });
    design.bindings["clock_plan"] = json!({"references_hz":{"clk":100000000}});
    let ir = xumi::compile_with_timing(
        "wave.xum",
        "module wave(in clk: clock, in d: bit, out q: bit) { drive q = d }",
        &Default::default(),
        &[("wave.xumt", "timing for wave { clock clk = 100MHz }")],
    )
    .unwrap()
    .timing;
    (design, ir)
}

#[test]
fn shared_clock_tracks_count_nets_and_enforce_scope() {
    let (mut design, mut ir) = controller();
    let report = design.run(&ir).unwrap();
    assert_eq!(
        report["scenarios"]["network"]["tracks"]["horizontal"]["nets"],
        json!([0])
    );
    design.bindings["sites"][4]["region"] = json!("west");
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("unreachable clock region"));
    design.bindings["sites"][4]["region"] = json!("east");
    design.bindings["scenarios"]["network"]["banks"]["clk"] = json!("b");
    assert!(design.run(&ir).unwrap_err().contains("wrong bank"));
    design.bindings["scenarios"]["network"]["banks"]["clk"] = json!("a");
    assert_eq!(design.run(&ir).unwrap(), report);
    // Route an independent primary through the same shared track.
    design.bindings["scenarios"]["network"]["controllers"] = json!({});
    design.bindings["clock_plan"] = Value::Null;
    design.cell("osc", "other", &[], &[("O", 6, 13)]);
    design.cell(
        "register",
        "remote",
        &[("CLK", 6, 14), ("D", 4, 9)],
        &[("Q", 7, 15)],
    );
    design.bindings["sites"][7]["region"] = json!("east");
    design.route(6, 13, 14, "remote", [6, 10]);
    let second = controller().1.clocks.remove("clk").unwrap();
    ir.clocks.insert("other".into(), second);
    let network = &mut design.bindings["scenarios"]["network"];
    network["banks"]["other"] = json!("a");
    network["tracks"]["horizontal"]["switches"] = json!(["launch", "capture", "remote"]);
    assert!(design.run(&ir).unwrap_err().contains("capacity 1 exceeded"));
    design.bindings["scenarios"]["network"]["tracks"]["horizontal"]["capacity"] = json!(2);
    assert_eq!(design.run(&ir).unwrap()["scenarios"]["status"], "met");
    design.bindings["scenarios"]["network"]["tracks"]["horizontal"]["switches"] = json!(["first"]);
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("clock track used for data"));
}

#[test]
fn pll_checks_every_physical_output_pfd_vco_and_feedback() {
    let (mut design, ir) = controller();
    let report = design.run(&ir).unwrap();
    let source = &report["scenarios"]["network"]["controllers"]["unit"]["sources"]["clk"];
    assert_eq!(source["vco_hz"], "1000000000");
    assert_eq!(source["outputs"]["launch"]["hz"], "100000000");
    assert_eq!(source["outputs"]["capture"]["hz"], "100000000");
    let pointer = "/scenarios/network/controllers/unit";
    design.bindings.pointer_mut(pointer).unwrap()["outputs"]["capture"]["divide"] = json!(5);
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("supplies 200000000 Hz"));
    let unit = design.bindings.pointer_mut(pointer).unwrap();
    unit["outputs"]["launch"]["divide"] = json!(5);
    unit["pll"]["multiply"] = json!(5);
    assert!(design.run(&ir).unwrap_err().contains("VCO 500000000 Hz"));
    design.bindings["clock_plan"]["references_hz"]["clk"] = json!(24000000);
    design.bindings.pointer_mut(pointer).unwrap()["pll"]["input_divide"] = json!(3);
    assert!(design.run(&ir).unwrap_err().contains("PFD 8000000 Hz"));
    let (mut design, ir) = controller();
    design.bindings.pointer_mut(pointer).unwrap()["pll"]["feedback"] = json!({"tap":"unused"});
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("unknown feedback tap"));
    design.bindings.pointer_mut(pointer).unwrap()["outputs"]["unused"] =
        json!({"divide":10,"rise":[0,1],"fall":[1,2]});
    design.graph.edges[0].push(Edge {
        to: 8,
        start: 0,
        count: 0,
        delay_ps: 1,
        invert: false,
    });
    design.bindings["switches"]
        .as_array_mut()
        .unwrap()
        .push(json!({"name":"unused","from":0,"to":8,"index":2}));
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("not on an active branch"));
    design.bindings.pointer_mut(pointer).unwrap()["pll"]["feedback"] = json!({"counter":"unused"});
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("feedback counter unused is not on an active branch"));
}

#[test]
fn feedback_position_sets_the_shared_carrier_for_all_active_outputs() {
    let (mut design, ir) = controller();
    let unit = "/scenarios/network/controllers/unit";
    let control = design.bindings.pointer_mut(unit).unwrap();
    control["outputs"]["capture"]["divide"] = json!(20);
    control["outputs"]["launch"]["divide"] = json!(20);
    control["pll"]["vco_hz"] = json!([2_200_000_000u64, 5_500_000_000u64]);
    control["pll"]["post_divider"] =
        json!({"divide":2,"divide_range":[1,4],"max_hz":4_000_000_000u64});
    for (feedback, multiplier) in [
        (json!("internal"), 40),
        (json!({"tap":"capture"}), 40),
        (json!("post_divider"), 20),
        (json!({"counter":"capture"}), 1),
    ] {
        let control = design.bindings.pointer_mut(unit).unwrap();
        control["pll"]["multiply"] = json!(multiplier);
        control["pll"]["feedback"] = feedback;
        let report = design.run(&ir).unwrap();
        let src = &report["scenarios"]["network"]["controllers"]["unit"]["sources"]["clk"];
        assert_eq!(src["vco_hz"], "4000000000");
        assert_eq!(src["post_hz"], "2000000000");
        assert_eq!(src["outputs"]["capture"]["hz"], "100000000");
        assert_eq!(src["outputs"]["launch"]["hz"], "100000000");
    }

    // The reference divided by three is not an integer number of Hz.
    let control = design.bindings.pointer_mut(unit).unwrap();
    control["pll"]["multiply"] = json!(3);
    control["pll"]["input_divide"] = json!(3);
    let good = control.clone();
    let original = design.run(&ir).unwrap();
    let src = &original["scenarios"]["network"]["controllers"]["unit"]["sources"]["clk"];
    assert_eq!(src["pfd_hz"], "100000000/3");
    assert_eq!(src["feedback_divide"], 20);
    for (path, value, why) in [
        (
            "/outputs/launch/divide",
            json!(10),
            "launch supplies 200000000 Hz",
        ),
        (
            "/outputs/capture/divide",
            json!(25),
            "launch supplies 125000000 Hz",
        ),
        (
            "/pll/post_divider/divide",
            json!(0),
            "invalid PLL post-divider",
        ),
        (
            "/pll/post_divider/divide",
            json!(5),
            "invalid PLL post-divider",
        ),
        (
            "/pll/post_divider/divide_range",
            json!([0, 4]),
            "invalid PLL post-divider",
        ),
        (
            "/pll/post_divider/max_hz",
            json!(0),
            "invalid post-divider frequency",
        ),
        (
            "/pll/feedback",
            json!({"counter":"absent"}),
            "unknown feedback tap",
        ),
    ] {
        let control = design.bindings.pointer_mut(unit).unwrap();
        *control.pointer_mut(path).unwrap() = value;
        assert!(design.run(&ir).unwrap_err().contains(why), "{path}");
        *design.bindings.pointer_mut(unit).unwrap() = good.clone();
    }
    for (min, why) in [
        (0, "invalid post-divider frequency"),
        (4_000_000_001u64, "invalid post-divider frequency"),
        (2_000_000_001, "post-divider 2000000000 Hz outside"),
    ] {
        design.bindings.pointer_mut(unit).unwrap()["pll"]["post_divider"]["min_hz"] = json!(min);
        assert!(design.run(&ir).unwrap_err().contains(why));
    }
    let control = design.bindings.pointer_mut(unit).unwrap();
    control["pll"]["feedback"] = json!("post_divider");
    control["pll"]
        .as_object_mut()
        .unwrap()
        .remove("post_divider");
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("requires post_divider"));
    let control = design.bindings.pointer_mut(unit).unwrap();
    control["pll"]["feedback"] = json!({"counter":"launch"});
    control["pll"]["vco_hz"] = json!([2_000_000_000, 2_000_000_000]);
    let report = design.run(&ir).unwrap();
    let src = &report["scenarios"]["network"]["controllers"]["unit"]["sources"]["clk"];
    assert_eq!(src["vco_hz"], "2000000000");
    assert_eq!(src["feedback_divide"], 20);
    assert!(src.get("post_hz").is_none());
    *design.bindings.pointer_mut(unit).unwrap() = good;
    assert_eq!(design.run(&ir).unwrap(), original);
}

// Physical connection from the alternate pad to an independent mux input.
// The primary placement must already program the pad and branch enables.
fn connect_spare(design: &mut Fixture) {
    design.device.sites[2].writes.push(3);
    design.device.sites[4].writes.push(5);
    design.device.sites[5].writes.push(3);
    design.graph.writes.push(5);
    design.bindings["wires"] = json!((0..16).map(|i| format!("w{i}")).collect::<Vec<_>>());
    for (binding, site) in design.bindings["sites"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .zip(&design.device.sites)
    {
        binding["name"] = json!(site.name);
    }
    design.bindings["pools"] = json!({"ports":2});
    design.bindings["sites"][5]["claims"] = json!({"ports":1});
    design.bindings["switches"][0]["claims"] = json!({"ports":1});
    for (name, from, to, count) in [("entry", 12, 10, 1), ("contact", 10, 11, 0)] {
        design.graph.edges[from].push(Edge {
            to,
            start: 0,
            count,
            delay_ps: 1,
            invert: false,
        });
        design.bindings["switches"]
            .as_array_mut()
            .unwrap()
            .push(json!({
                "name":name,"from":from,"to":to,"index":0
            }));
        design.bindings["scenarios"]["corners"]["slow"]["switches"][name] = json!([1, 1]);
    }
    let network = &mut design.bindings["scenarios"]["network"];
    network["tracks"]["horizontal"]["capacity"] = json!(2);
    network["tracks"]["horizontal"]["switches"] = json!(["launch", "capture", "entry"]);
    network["controllers"]["unit"]["inputs"] = json!({
        "alt":{"site":"alternative","terminal":"w11","switches":["entry","contact"]}
    });
}

#[test]
fn alternate_needs_a_complete_live_path_and_joint_capacity() {
    let (mut design, ir) = controller();
    let primary = design.run(&ir).unwrap();
    assert!(primary["scenarios"]["network"]
        .get("backup_roots")
        .is_none());
    design.bindings["clock_plan"]["references_hz"]["alt"] = json!(100000000);
    design.bindings["clock_plan"]["events"] = json!({"unit":[
        {"at_ps":0,"source":"clk","present":true,"enable":true,"reset":true,"acquired":false,"expect_locked":false,"expect_valid":false},
        {"at_ps":1,"source":"alt","present":true,"enable":true,"reset":true,"acquired":false,"expect_locked":false,"expect_valid":false},
        {"at_ps":10000,"source":"alt","present":true,"enable":true,"reset":false,"acquired":true,"expect_locked":true,"expect_valid":true},
        {"at_ps":10001,"source":"alt","present":true,"enable":true,"reset":false,"acquired":false,"expect_locked":true,"expect_valid":true}
    ]});
    assert!(design.run(&ir).unwrap_err().contains("no physical input"));
    connect_spare(&mut design);
    let good = design.run(&ir).unwrap();
    let network = &good["scenarios"]["network"];
    assert_eq!(network["backup_roots"], json!([12]));
    assert_eq!(network["occupied"], json!({"ports":2}));
    assert_eq!(network["tracks"]["horizontal"]["nets"], json!([0, 5]));
    assert_eq!(
        network["controllers"]["unit"]["sources"]["alt"]["connection"]["terminal"],
        "w11"
    );
    assert_eq!(row(&good, "slow", "end", "hold")["slack_ps"], "0");
    let bound = design.bindings.clone();
    for (path, value, reason) in [
        (
            "/scenarios/network/controllers/unit/inputs/alt/switches",
            json!(["contact"]),
            "disconnected",
        ),
        (
            "/scenarios/network/controllers/unit/inputs/alt/terminal",
            json!("w10"),
            "missing alternate connection",
        ),
        (
            "/scenarios/network/controllers/unit/inputs/alt/terminal",
            json!("unknown"),
            "unknown controller terminal",
        ),
        (
            "/scenarios/network/controllers/unit/inputs/alt/site",
            json!("site0"),
            "matching clock pad",
        ),
        (
            "/scenarios/network/tracks/horizontal/capacity",
            json!(1),
            "capacity 1 exceeded",
        ),
        ("/pools/ports", json!(1), "pool ports exceeds capacity"),
    ] {
        *design.bindings.pointer_mut(path).unwrap() = value;
        let problem = design.run(&ir).unwrap_err();
        assert!(problem.contains(reason), "{problem}");
        design.bindings = bound.clone();
    }
    design.bindings["scenarios"]["corners"]["slow"]["switches"]
        .as_object_mut()
        .unwrap()
        .remove("contact");
    assert_eq!(
        design.run(&ir).unwrap()["scenarios"]["status"],
        "incomplete"
    );
    design.bindings = bound;
    design.graph.edges[10][0].invert = true;
    assert!(design.run(&ir).unwrap_err().contains("inverted alternate"));
    design.graph.edges[10][0].invert = false;
    design.device.sites[5].resources[0] = 2;
    assert!(design.run(&ir).unwrap_err().contains("already occupied"));
    design.device.sites[5].resources[0] = 9;
    for (site, write) in [(2, 3), (4, 5)] {
        design.device.sites[site].writes.clear();
        assert!(design
            .run(&ir)
            .unwrap_err()
            .contains("not present in the image"));
        design.device.sites[site].writes.push(write);
    }
    assert_eq!(design.run(&ir).unwrap(), good);
}

#[test]
fn stop_switch_gate_and_reset_use_independent_time() {
    let duplicate = r#"{"references_hz":{"A":100000000,"A":200000000}}"#;
    assert!(serde_json::from_str::<xumi::fabric::timing::ClockPlan>(duplicate).is_err());
    let (mut design, ir) = controller();
    design.bindings["clock_plan"]["references_hz"]["alt"] = json!(100000000);
    design.bindings["clock_plan"]["events"] = json!({"unit":[
        {"at_ps":0,"source":"clk","present":true,"enable":true,"reset":false,"acquired":true,"expect_locked":true,"expect_valid":true},
        {"at_ps":10,"source":"clk","present":false,"enable":true,"reset":false,"acquired":false,"expect_locked":false,"expect_valid":false},
        {"at_ps":20,"source":"clk","present":false,"enable":true,"reset":true,"acquired":false,"expect_locked":false,"expect_valid":false},
        {"at_ps":30,"source":"alt","present":true,"enable":true,"reset":true,"acquired":false,"expect_locked":false,"expect_valid":false},
        {"at_ps":10020,"source":"alt","present":true,"enable":true,"reset":false,"acquired":false,"expect_locked":false,"expect_valid":false},
        {"at_ps":11000,"source":"alt","present":true,"enable":false,"reset":false,"acquired":true,"expect_locked":true,"expect_valid":false},
        {"at_ps":12000,"source":"alt","present":true,"enable":true,"reset":false,"acquired":false,"expect_locked":true,"expect_valid":true}
    ]});
    connect_spare(&mut design);
    let active = design.run(&ir).unwrap();
    let events = &active["scenarios"]["network"]["controllers"]["unit"]["events"];
    assert_eq!(events[1]["locked"], false);
    assert_eq!(events[5]["valid"], false);
    assert_eq!(events[6]["valid"], true);
    design.bindings["scenarios"]["network"]["controllers"]["unit"]["pll"]["loss"] = json!("retain");
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("10 ps: observed locked"));
    design.bindings["clock_plan"]["events"]["unit"][1]["expect_locked"] = json!(true);
    let retained = design.run(&ir).unwrap();
    let lost = &retained["scenarios"]["network"]["controllers"]["unit"]["events"][1];
    assert_eq!(lost["locked"], true);
    assert_eq!(lost["valid"], false);
    design.bindings["clock_plan"]["events"]["unit"][4]["at_ps"] = json!(10019);
    assert!(design.run(&ir).unwrap_err().contains("reset too short"));
    design.bindings["clock_plan"]["events"]["unit"][4]["at_ps"] = json!(10020);
    design.bindings["scenarios"]["network"]["banks"]["alt"] = json!("b");
    assert!(design.run(&ir).unwrap_err().contains("crosses bank"));
    design.bindings["scenarios"]["network"]["banks"]["alt"] = json!("a");
    design.bindings["scenarios"]["network"]["controllers"]["unit"]["dynamic"] = json!(false);
    assert!(design.run(&ir).unwrap_err().contains("cannot switch"));
}

#[test]
fn product_missing_high_bit_arc_does_not_hide_the_other_outputs() {
    let mut design = Fixture::new();
    design.bindings["modes"]["product"] = json!({
        "kind":"product:u2xu2","ports":{"A0":"a","A1":"b","B0":"c","B1":"d",
            "Q0":"z0","Q1":"z1","Q2":"z2","Q3":"z3"},"timing":{}
    });
    for pin in ["a", "b", "c", "d"] {
        design.bindings["scenarios"]["corners"]["slow"]["cells"]["product"]["comb"][pin] =
            json!({"z0":[2,8],"z1":[3,9],"z2":[4,10],"z3":[5,11]});
    }
    for index in 0..4 {
        design.cell(
            "receive",
            &format!("d[{index}]"),
            &[],
            &[("O", index, index as u32)],
        );
        design.cell(
            "send",
            &format!("q[{index}]"),
            &[("I", index + 4, index as u32 + 4)],
            &[],
        );
    }
    design.cell(
        "product",
        "multiply",
        &[("A0", 0, 0), ("A1", 1, 1), ("B0", 2, 2), ("B1", 3, 3)],
        &[("Q0", 4, 4), ("Q1", 5, 5), ("Q2", 6, 6), ("Q3", 7, 7)],
    );
    let ir = xumi::compile_with_timing(
        "ports.xum",
        "module ports(in clk: clock, in d: uint[4], out q: uint[4]) { drive q = d }",
        &Default::default(),
        &[(
            "ports.xumt",
            "timing for ports {
           clock clk = 100MHz
           input d relative rising(clk) min 0ps max 0ps
           output q relative rising(clk) min 0ps max 0ps
        }",
        )],
    )
    .unwrap()
    .timing;
    let ok = design.run(&ir).unwrap();
    assert_eq!(row(&ok, "slow", "q[0]", "setup")["slack_ps"], "9971");
    assert_eq!(row(&ok, "slow", "q[3]", "setup")["slack_ps"], "9968");
    design.bindings["scenarios"]["corners"]["slow"]["cells"]["product"]["comb"]["b"]
        .as_object_mut()
        .unwrap()
        .remove("z3");
    let bad = design.run(&ir).unwrap();
    assert_eq!(
        row(&bad, "slow", "q[0]", "setup"),
        row(&ok, "slow", "q[0]", "setup")
    );
    assert_eq!(bad["scenarios"]["status"], "incomplete");
    let missing = objectives(&bad).unwrap().missing;
    assert_eq!(missing.len(), 2);
    assert!(missing.iter().all(|message| message.contains("A1->Q3")));
}

#[test]
fn simultaneous_events_do_not_merge_two_independent_controllers() {
    let (mut design, mut ir) = controller();
    design.cell("osc", "other", &[], &[("O", 6, 13)]);
    design.cell(
        "register",
        "remote",
        &[("CLK", 6, 14), ("D", 4, 9)],
        &[("Q", 7, 15)],
    );
    design.route(6, 13, 14, "remote", [6, 10]);
    let second = xumi::compile_with_timing(
        "second.xum",
        "module second(in other: clock, in d: bit, out q: bit) { drive q = d }",
        &Default::default(),
        &[("second.xumt", "timing for second { clock other = 50MHz }")],
    )
    .unwrap();
    ir.clocks.extend(second.timing.clocks);
    let network = &mut design.bindings["scenarios"]["network"];
    network["banks"]["other"] = json!("b");
    let controls = &mut network["controllers"];
    controls["backup"] = controls["unit"].clone();
    controls["backup"]["sources"] = json!(["other"]);
    controls["backup"]["outputs"] = json!({"remote":{"divide":20,"rise":[0,1],"fall":[1,2]}});
    controls["backup"]["pll"]["multiply"] = json!(20);
    controls["backup"]["pll"]["feedback"] = json!("internal");
    controls["backup"]["pll"]["loss"] = json!("retain");
    let board = &mut design.bindings["clock_plan"];
    board["references_hz"]["other"] = json!(50000000);
    for (id, pad, retained) in [("unit", "clk", false), ("backup", "other", true)] {
        board["events"][id] = json!([
            {"at_ps":0,"source":pad,"present":true,"enable":true,"reset":false,"acquired":true,"expect_locked":true,"expect_valid":true},
            {"at_ps":100,"source":pad,"present":false,"enable":true,"reset":false,"acquired":false,"expect_locked":retained,"expect_valid":false}
        ]);
    }
    let report = design.run(&ir).unwrap();
    let clocks = &report["scenarios"]["network"]["controllers"];
    assert_eq!(clocks["unit"]["events"][1]["locked"], false);
    assert_eq!(clocks["backup"]["events"][1]["locked"], true);
    for id in ["unit", "backup"] {
        assert_eq!(clocks[id]["events"][1]["valid"], false);
    }
    let clean = design.bindings["clock_plan"].clone();
    for (path, value, issue) in [
        ("/events/backup/1/source", json!("ghost"), "cannot switch"),
        ("/events/backup/1/at_ps", json!(0), "non-increasing"),
        ("/events/unit/1/acquired", json!(true), "impossible lock"),
        ("/references_hz/other", json!(50000001), "instead of"),
    ] {
        *design.bindings["clock_plan"].pointer_mut(path).unwrap() = value;
        assert!(design.run(&ir).unwrap_err().contains(issue));
        design.bindings["clock_plan"] = clean.clone();
    }
    design.bindings["clock_plan"]["events"]["ghost"] = json!([]);
    assert!(design
        .run(&ir)
        .unwrap_err()
        .contains("unused clock controller"));
    design.bindings["clock_plan"] = clean;
    assert_eq!(design.run(&ir).unwrap(), report);
    let duplicate = r#"{"releases":{"rst":{"clock":"clk","rising":true,"min_ps":5,"max_ps":20},
        "rst":{"clock":"other","rising":true,"min_ps":5,"max_ps":20}}}"#;
    assert!(serde_json::from_str::<xumi::fabric::timing::ClockPlan>(duplicate).is_err());
}

#[test]
fn dual_port_storage_uses_distinct_clock_branches_and_actual_write_edges() {
    let mut design = Fixture::new();
    design.bindings["modes"]["memory"] = json!({"kind":"ram_new_2x1",
        "ports":{"RCLK":"read","WCLK":"write","WE":"commit","Q0":"value"},"timing":{}});
    let corner = &mut design.bindings["scenarios"]["corners"]["slow"];
    corner["cells"]["memory"] = json!({"tcq":{"value":[5,25]},"setup":{"commit":12},"hold":{"commit":5},
        "pulse":{"read":[20,30],"write":[20,30]}});
    corner["clock_edges"] =
        json!([{"switch":"right","bit":0,"value":true,"rising":false,"delay_ps":[16,20]}]);
    design.cell("osc", "clk", &[], &[("O", 0, 0)]);
    design.cell("receive", "d", &[], &[("O", 1, 3)]);
    design.cell(
        "memory",
        "ram",
        &[("RCLK", 0, 1), ("WCLK", 0, 2), ("WE", 1, 3)],
        &[("Q0", 2, 4)],
    );
    design.cell("send", "q", &[("I", 2, 4)], &[]);
    design.route(0, 0, 1, "left", [2, 6]);
    design.route(0, 0, 2, "right", [6, 10]);
    for (kind, setup) in [
        ("ram_new_2x1", "165"),
        ("ram_old_2x1", "165"),
        ("ram_fall_2x1", "55"),
    ] {
        design.bindings["modes"]["memory"]["kind"] = json!(kind);
        design.device.sites[2].kind = kind.into();
        design.circuit.cells[2].kind = kind.into();
        let report = design.report();
        assert_eq!(row(&report, "slow", "ram", "setup")["slack_ps"], setup);
        assert_eq!(row(&report, "slow", "q", "setup")["path"]["launch_ps"], 18);
        assert_eq!(row(&report, "slow", "q", "hold")["path"]["launch_ps"], 10);
        let checks = report["scenarios"]["corners"]["slow"]["checks"]
            .as_array()
            .unwrap();
        for pin in ["RCLK", "WCLK"] {
            assert_eq!(checks.iter().filter(|r| r["pin"] == pin).count(), 2);
        }
        if kind == "ram_fall_2x1" {
            assert_eq!(row(&report, "slow", "ram", "hold")["slack_ps"], "90");
        }
    }
}

#[test]
fn missing_bound_preserves_checks_and_only_withholds_affected_margins() {
    let mut design = Fixture::sequential();
    let original = design.report();
    let targets = objectives(&original).unwrap().required;
    for (arc, min, max) in [
        ("/switches/first", 4, 15),
        ("/cells/invert/comb/x/y", 7, 50),
        ("/cells/register/tcq/out", 5, 25),
    ] {
        for (data, known, margin, gap) in [
            (json!({"max":max}), "setup", "84", "hold"),
            (json!({"min":min}), "hold", "2", "setup"),
        ] {
            *design.bindings["scenarios"]["corners"]["slow"]
                .pointer_mut(arc)
                .unwrap() = data;
            let report = design.report();
            assert_eq!(row(&report, "slow", "end", known)["slack_ps"], margin);
            let unknown = row(&report, "slow", "end", gap);
            assert!(unknown["slack_ps"].is_null() && unknown["missing"].is_string());
            assert_eq!(report["scenarios"]["status"], "incomplete");
            let analysis = objectives(&report).unwrap();
            assert_eq!(analysis.required, targets);
            assert_eq!(analysis.missing.len(), 1);
            assert_eq!(analysis.slacks.len(), 5);
        }
        *design.bindings["scenarios"]["corners"]["slow"]
            .pointer_mut(arc)
            .unwrap() = json!([min, max]);
        assert_eq!(design.report(), original);
    }

    // A missing hold cannot make the remaining setup violation disappear.
    let corners = &mut design.bindings["scenarios"]["corners"];
    corners["fast"] = corners["slow"].clone();
    corners["fast"]["cells"]["invert"]["comb"]["x"]["y"] = json!([4, 30]);
    corners["slow"]["switches"]["first"] = json!({"max":100});
    let report = design.report();
    assert_eq!(report["scenarios"]["status"], "incomplete");
    assert_eq!(report["scenarios"]["negative_slack"], 2);
    assert_eq!(row(&report, "slow", "end", "setup")["slack_ps"], "-1");
    assert_eq!(row(&report, "fast", "end", "hold")["slack_ps"], "-1");
}

#[test]
fn launch_and_capture_use_opposite_clock_bounds() {
    let mut design = Fixture::sequential();
    for (name, partial, known, margin, gap) in [
        ("launch", json!({"max":6}), "setup", "84", "hold"),
        ("capture", json!({"max":10}), "hold", "2", "setup"),
        ("launch", json!({"min":2}), "hold", "2", "setup"),
        ("capture", json!({"min":6}), "setup", "84", "hold"),
    ] {
        let switches = &mut design.bindings["scenarios"]["corners"]["slow"]["switches"];
        let original = switches[name].take();
        switches[name] = partial;
        let report = design.report();
        assert_eq!(row(&report, "slow", "end", known)["slack_ps"], margin);
        assert!(row(&report, "slow", "end", gap)["slack_ps"].is_null());
        assert_eq!(report["scenarios"]["missing"], 3);
        design.bindings["scenarios"]["corners"]["slow"]["switches"][name] = original;
    }
    design.bindings["scenarios"]["corners"]["slow"]["clock_edges"] = json!([{
        "switch":"launch","bit":0,"value":true,"rising":false,"delay_ps":{"max":16}
    }]);
    let report = design.report();
    assert_eq!(report["scenarios"]["missing"], 1);
    let high = row(&report, "slow", "start", "pulse_high");
    assert_eq!(high["path"]["fall_ps"], json!([null, 28]));
    assert_eq!(high["path"]["rise_ps"], json!([10, 18]));
    assert!(high["slack_ps"].is_null());
    assert_eq!(row(&report, "slow", "start", "pulse_low")["slack_ps"], "72");
    design.device.ones.clear();
    let restored = design.report();
    assert_eq!(
        row(&restored, "slow", "start", "pulse_high")["slack_ps"],
        "52"
    );
    assert_eq!(
        row(&restored, "slow", "start", "pulse_low")["slack_ps"],
        "82"
    );
}

#[test]
fn included_pad_requires_the_declared_direct_q_and_its_measured_side() {
    let mut design = Fixture::sequential();
    design.cell("send", "q", &[("I", 3, 7)], &[]);
    let claim = json!({"included_in_tcq":"register"});
    let modes = &mut design.bindings["modes"];
    modes["other"] = modes["register"].clone();
    let cells = &mut design.bindings["scenarios"]["corners"]["slow"]["cells"];
    cells["other"] = cells["register"].clone();
    cells["send"]["comb"]["sense"]["PAD"] = claim.clone();
    let baseline = design.report();
    let setup = row(&baseline, "slow", "q", "setup");
    assert_eq!(setup["slack_ps"], "13"); // 80 - 22 - 25 - 20
    assert_eq!(row(&baseline, "slow", "q", "hold")["slack_ps"], "134");
    assert_eq!(
        setup["path"]["arcs"][1]["included_in_tcq"],
        json!({"mode":"register","cell":4,"pin":"out"})
    );

    let incomplete = |d: &Fixture, kind: &str| {
        let report = d.report();
        let check = row(&report, "slow", "q", kind);
        assert!(check["slack_ps"].is_null());
        assert!(check["missing"]
            .as_str()
            .unwrap()
            .contains("missing comb q.I->PAD"));
        let pad = check["path"]["arcs"].as_array().unwrap().last().unwrap();
        assert!(pad["delay_ps"].is_null() && pad.get("included_in_tcq").is_none());
    };
    design.bindings["sites"][4]["mode"] = json!("other");
    incomplete(&design, "setup");
    design.bindings["sites"][4]["mode"] = json!("register");
    let tcq = "/scenarios/corners/slow/cells/register/tcq";
    *design.bindings.pointer_mut(tcq).unwrap() = json!({"out":{"min":5}});
    incomplete(&design, "setup");
    assert_eq!(
        row(&design.report(), "slow", "q", "hold")["slack_ps"],
        "134"
    );
    *design.bindings.pointer_mut(tcq).unwrap() = json!({});
    incomplete(&design, "hold");
    *design.bindings.pointer_mut(tcq).unwrap() = json!({"out":[5,25]});
    let pad = "/scenarios/corners/slow/cells/send/comb";
    for invalid in [
        json!([0, 0]),
        json!({"included_in_tcq":"register","min":1}),
        json!({"included_in_tcq":"unknown"}),
        json!({"included_in_tcq":"invert"}),
    ] {
        *design.bindings.pointer_mut(pad).unwrap() = json!({"sense":{"PAD":invalid}});
        assert!(design.run(&constraints()).is_err());
    }
    *design.bindings.pointer_mut(pad).unwrap() = json!({});
    incomplete(&design, "setup");
    *design.bindings.pointer_mut(pad).unwrap() = json!({"sense":{"PAD":claim}});
    assert_eq!(design.report(), baseline);
    design.device.sites[5].pins.insert("I".into(), 8);
    design.route(3, 7, 8, "detour", [1, 2]);
    incomplete(&design, "hold");

    let mut feedthrough = Fixture::new();
    feedthrough.cell("receive", "d", &[], &[("O", 0, 0)]);
    feedthrough.cell("send", "q", &[("I", 0, 0)], &[]);
    *feedthrough.bindings.pointer_mut(pad).unwrap() = json!({"sense":{"PAD":claim}});
    incomplete(&feedthrough, "setup");
}
