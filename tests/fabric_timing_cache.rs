//! Hand-derived paths in docs/stage-193-timing.md. Every reused result is
//! also compared with a clean run, including path IDs and missing coverage.
use serde_json::{json, Value};
use xumi::fabric::{
    description::{compile, Description},
    timing::{analyze_bound, analyze_incremental, TimingCache},
    Cell, Circuit, Layout, PinMap,
};
use xumi::timing::TimingIr;

const TABLE: &str = include_str!("../experiments/stage184/description/device.toml");
const CLOCK: &str = include_str!("../experiments/stage189/sample/device.toml");
const CLOCK_PINS: &str = include_str!("../experiments/stage189/sample/pins.json");
const CLOCK_DESIGN: &str = include_str!("../experiments/stage189/sample/one.xum");

struct Case {
    part: Description,
    circuit: Circuit,
    pins: PinMap,
    layout: Layout,
    constraints: TimingIr,
}

impl Case {
    fn table(source: &str) -> Self {
        let part = compile(source).unwrap();
        let circuit = serde_json::from_value(json!({"cells":[
            {"name":"a","kind":"input","inputs":{},"outputs":{"O":0},"params":[]},
            {"name":"b","kind":"input","inputs":{},"outputs":{"O":1},"params":[]},
            {"name":"pair","kind":"lut","inputs":{"I0":0,"I1":1},"outputs":{"O":2},"params":[0,1,1,0]},
            {"name":"q","kind":"output","inputs":{"I":2},"outputs":{},"params":[]}
        ]})).unwrap();
        let layout = Layout {
            sites: vec![0, 1, 2, 3],
            routes: [(0, vec![(0, 0)]), (1, vec![(1, 0)]), (2, vec![(4, 0)])].into(),
        };
        let pins = serde_json::from_value(json!({"a":"1","b":"2","q":"3"})).unwrap();
        Self {
            part,
            circuit,
            layout,
            pins,
            constraints: TimingIr::default(),
        }
    }

    fn run(&self, prior: Option<&TimingCache>) -> (Value, Value) {
        let Description {
            device,
            graph,
            bindings,
        } = &self.part;
        device
            .configure(graph, &self.circuit, &self.pins, &self.layout)
            .unwrap();
        let (report, work) = analyze_incremental(
            device,
            graph,
            &self.circuit,
            &self.layout,
            &self.constraints,
            bindings,
            prior,
        )
        .unwrap();
        let clean = analyze_bound(
            device,
            graph,
            &self.circuit,
            &self.layout,
            &self.constraints,
            bindings,
        )
        .unwrap();
        assert_eq!(report, clean);
        (report, work)
    }

    fn capture(&self, report: &Value) -> TimingCache {
        TimingCache::capture(&self.circuit, &self.layout, report)
    }
}

#[test]
fn changing_a_truth_table_can_reuse_both_input_paths() {
    let mut case = Case::table(TABLE);
    let (original, work) = case.run(None);
    assert_eq!(work["recomputed_paths"], 2);
    assert_eq!(original["paths"][0]["delay_ps"], 55);
    assert_eq!(original["paths"][1]["delay_ps"], 57);
    let mut cache = case.capture(&original);
    for truth in [[0, 0, 0, 1], [0, 1, 1, 0]] {
        case.circuit.cells[2].params = truth.to_vec();
        let (report, work) = case.run(Some(&cache));
        assert_eq!(work["action"], "reuse");
        assert_eq!(work["reused_paths"], 2);
        assert_eq!(report, original);
        cache = case.capture(&report);
    }
    // Numeric net and wire IDs alone cannot bind a renamed endpoint.
    case.circuit.cells[2].name = "other".into();
    let (_, work) = case.run(Some(&cache));
    assert_eq!(work["reason"], "topology");
    assert_eq!(work["reused_paths"], 0);
}

#[test]
fn reconvergent_branches_reopen_the_loser_and_keep_an_unaffected_tap() {
    let prefix = TABLE
        .split_once("[[switches]]")
        .unwrap()
        .0
        .replace("\"sink\"]", "\"sink\",\"trunk\",\"tap\"]")
        .replace("\"q_pad\"]\nbits", "\"q_pad\",\"tap_pad\"]\nbits");
    let tail = r#"
[[sites]]
name="tap-out"
mode="send"
x=2
y=1
resources=["tap_pad"]
pad="4"
pins={sense="tap"}

[[switches]]
name="start"
from="east"
to="trunk"
writes=[]
delay_ps=3
[[switches]]
name="tap"
from="trunk"
to="tap"
writes=[]
delay_ps=4
[[switches]]
name="high"
from="trunk"
to="north"
writes=[]
delay_ps=7
[[switches]]
name="fast"
from="trunk"
to="south"
writes=[{bit=4,value=true}]
delay_ps=7
[[switches]]
name="slow"
from="trunk"
to="south"
writes=[{bit=5,value=true}]
delay_ps=27
[[switches]]
name="missing"
from="trunk"
to="south"
writes=[{bit=6,value=true}]
[[switches]]
name="out"
from="source"
to="sink"
writes=[]
delay_ps=7
"#;
    let mut case = Case::table(&format!("{prefix}{tail}"));
    case.pins.insert("tap".into(), "4".into());
    case.circuit.cells[2].inputs.insert("I1".into(), 0);
    case.circuit.cells.push(Cell {
        name: "tap".into(),
        kind: "output".into(),
        inputs: [("I".into(), 0)].into(),
        ..Default::default()
    });
    case.layout.sites.push(4);
    case.layout.routes.insert(1, vec![]);
    case.layout
        .routes
        .insert(0, vec![(0, 0), (6, 0), (6, 1), (6, 2)]);
    let (initial, _) = case.run(None);
    // 11 + 3 + 7 + 19 + 7 + 13; tap = 11 + 3 + 4 + 13.
    assert_eq!(initial["paths"][0]["delay_ps"], 60);
    assert_eq!(initial["paths"][1]["delay_ps"], 31);
    let mut cache = case.capture(&initial);
    for (switch, expected, missing) in [(3, 78, 0), (4, 60, 1), (2, 60, 0)] {
        case.layout.routes.get_mut(&0).unwrap()[3] = (6, switch);
        let (report, work) = case.run(Some(&cache));
        assert_eq!(report["coverage"]["missing_paths"], missing);
        assert_eq!(report["paths"][0]["delay_ps"], expected);
        assert_eq!(
            report["paths"].as_array().unwrap().last().unwrap()["delay_ps"],
            31
        );
        assert_eq!(work["reused_paths"], 1);
        assert_eq!(work["recomputed_paths"], 1 + missing);
        if switch == 2 {
            assert_eq!(report, initial);
        }
        cache = case.capture(&report);
    }
}

fn condition_fixture(alternate: bool) -> Case {
    let extra = r#"
[modes.select]
role="logic"
inputs=[]
output="drive"
result="chosen"
nodes=[{name="chosen",op="table",address=[],start=0}]

[[sites]]
name="select"
mode="select"
x=3
y=1
resources=["select"]
pins={drive="select"}
base=4

[[sites]]
name="extra"
mode="select"
x=4
y=1
resources=["extra"]
pins={drive="extra"}
base=5
"#;
    let source = CLOCK
        .replace("\"stored\"]", "\"stored\",\"select\",\"extra\"]")
        .replacen("\"state\"]", "\"state\",\"select\",\"extra\"]", 1)
        .replace("rising = false, bit = 3", "rising = false, bit = 4");
    let mut data = format!("{source}\n{extra}");
    if alternate {
        data = data
            .replacen(
                r#""stored","select","extra"]"#,
                r#""stored","select","extra","alternate","secondary"]"#,
                1,
            )
            .replacen(
                r#""state","select","extra"]"#,
                r#""state","select","extra","spare"]"#,
                1,
            )
            .replace(
                r#"banks = {"1" = "west"}"#,
                r#"banks = {"1" = "west","4" = "west"}"#,
            )
            .replace(r#"sources = ["1"]"#, r#"sources = ["1","4"]"#)
            .replace("dynamic = false", "dynamic = true")
            .replace("switches = {tree =", "switches = {port_b=[1,2],tree =");
        data.push_str(
            r#"
[scenarios.network.controllers.unit.inputs."4"]
site="spare"
terminal="secondary"
switches=["port_b"]

[[sites]]
name="spare"
mode="reference"
pad="4"
resources=["spare"]
x=0
y=4
pins={pulse="alternate"}

[[switches]]
name="port_b"
from="alternate"
to="secondary"
writes=[{bit=5,value=false}]
"#,
        );
    }
    let mut part = compile(&data).unwrap();
    let mut pins: Value = serde_json::from_str(CLOCK_PINS).unwrap();
    if alternate {
        pins["clock_plan"]["references_hz"]["4"] = json!(100000000);
        pins["clock_plan"]["events"]["unit"]
            .as_array_mut()
            .unwrap()
            .push(json!({
                "at_ps":20000,"source":"4","present":true,"enable":true,
                "reset":false,"acquired":true,"expect_locked":true,"expect_valid":true
            }));
    }
    part.bindings["clock_plan"] = pins["clock_plan"].take();
    let circuit = serde_json::from_value(json!({"cells":[
        {"name":"clk","kind":"clock","inputs":{},"outputs":{"O":0},"params":[]},
        {"name":"d","kind":"input","inputs":{},"outputs":{"O":1},"params":[]},
        {"name":"q","kind":"output","inputs":{"I":2},"outputs":{},"params":[]},
        {"name":"sampled","kind":"dff","inputs":{"CLK":0,"D":1},"outputs":{"Q":2},"params":[]},
        {"name":"select","kind":"lut","inputs":{},"outputs":{"O":3},"params":[1]},
        {"name":"extra","kind":"lut","inputs":{},"outputs":{"O":4},"params":[0]}
    ]}))
    .unwrap();
    let layout = Layout {
        sites: vec![0, 1, 2, 3, 4, 5],
        routes: [
            (0, vec![(0, 0)]),
            (1, vec![(1, 0)]),
            (2, vec![(5, 0)]),
            (3, vec![]),
            (4, vec![]),
        ]
        .into(),
    };
    let constraints = xumi::compile_with_timing("one.xum", CLOCK_DESIGN, &Default::default(), &[])
        .unwrap()
        .timing;
    Case {
        part,
        circuit,
        layout,
        pins: serde_json::from_value(pins["pins"].take()).unwrap(),
        constraints,
    }
}

#[test]
fn a_conditional_falling_arc_cannot_mask_the_default_rising_arc() {
    let mut case = condition_fixture(false);
    let (before, _) = case.run(None);
    let mut cache = case.capture(&before);
    for (cell, bit, high, low) in [
        (5, 1, "4982", "4952"),
        (4, 0, "4972", "4962"),
        (4, 1, "4982", "4952"),
    ] {
        case.circuit.cells[cell].params[0] = bit;
        let (report, work) = case.run(Some(&cache));
        let corners = &report["scenarios"]["corners"];
        assert_eq!(corners["fast"], before["scenarios"]["corners"]["fast"]);
        assert_eq!(report["scenarios"]["checks"], 12);
        assert_eq!(work["reused_paths"], 3);
        if cell == 4 {
            assert_eq!(work["reused_corners"], json!(["fast"]));
            assert_eq!(work["recomputed_corners"], json!(["slow"]));
            assert_eq!(work["reason"], "condition");
        } else {
            assert_eq!(work["reused_corners"], json!(["fast", "slow"]));
            assert_eq!(work["action"], "reuse");
        }
        for (kind, margin) in [
            ("pulse_high", high),
            ("pulse_low", low),
            ("setup", "9869"),
            ("hold", "38"),
        ] {
            let row = corners["slow"]["checks"]
                .as_array()
                .unwrap()
                .iter()
                .find(|r| r["endpoint"] == "sampled" && r["check"] == kind)
                .unwrap();
            assert_eq!(row["slack_ps"], margin);
        }
        cache = case.capture(&report);
    }
}

#[test]
fn an_edit_that_disables_the_alternate_clock_must_not_reuse_the_old_report() {
    let mut case = condition_fixture(true);
    let (original, _) = case.run(None);
    assert_eq!(original["scenarios"]["network"]["backup_roots"], json!([8]));
    let prior = case.capture(&original);
    case.circuit.cells[5].params[0] = 1;
    for saved in [None, Some(&prior)] {
        let error = analyze_incremental(
            &case.part.device,
            &case.part.graph,
            &case.circuit,
            &case.layout,
            &case.constraints,
            &case.part.bindings,
            saved,
        )
        .unwrap_err();
        assert!(
            error.contains("conflicting configuration writes at bit 5"),
            "{error}"
        );
    }
    case.circuit.cells[5].params[0] = 0;
    let (recovered, _) = case.run(Some(&prior));
    assert_eq!(original, recovered);
}

#[test]
fn one_sided_clock_measurements_follow_the_active_condition_in_a_session() {
    let mut case = condition_fixture(false);
    case.part.bindings["scenarios"]["corners"]["slow"]["clock_edges"][0]["delay_ps"] =
        json!({"min":12});
    let (partial, _) = case.run(None);
    assert_eq!(partial["scenarios"]["missing"], 1);
    let mut cache = case.capture(&partial);
    for (bit, expected) in [(0, "met"), (1, "incomplete")] {
        case.circuit.cells[4].params[0] = bit;
        let (report, work) = case.run(Some(&cache));
        assert_eq!(work["reused_corners"], json!(["fast"]));
        assert_eq!(work["recomputed_corners"], json!(["slow"]));
        assert_eq!(report["scenarios"]["status"], expected);
        if bit == 1 {
            assert_eq!(report, partial);
        }
        cache = case.capture(&report);
    }
}
