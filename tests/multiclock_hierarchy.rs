//! Renamed clock pins cross two module boundaries. Both ancestors consume
//! child outputs from a different block, before the instance declaration.
use std::collections::BTreeMap;
use xumi::project::{Build, Project};
use xumi::sim::Values;

const TOP: &str = "module Top(in clkA:clock,in clkB:clock,in rst_n:reset,
    in data:bit @tx,out held:bit @tx,out seen:bit @rx) {
    domain rx = falling(clkB) reset async_sync low(rst_n)
    domain tx = rising(clkA) reset async_sync low(rst_n)
    sync tx { drive held = layer.h }
    sync rx {
        inst layer = Layer(w=clkA,r=clkB,reset_n=rst_n,x=data)
        drive seen = layer.y
    }
}";

const LAYER: &str = "module Layer(in r:clock,in w:clock,in reset_n:reset,
    in x:bit @send_side,out h:bit @send_side,out y:bit @receive) {
    domain send_side = rising(w) reset async_sync low(reset_n)
    domain receive = falling(r) reset async_sync low(reset_n)
    sync receive { drive y = leaf.b }
    sync send_side {
        inst leaf = Leaf(c2=r,c1=w,n=reset_n,d=x)
        drive h = leaf.a
    }
}";

const LEAF: &str = "module Leaf(in c1:clock,in c2:clock,in n:reset,
    in d:bit @from_domain,out a:bit @from_domain,out b:bit @to_domain) {
    domain from_domain = rising(c1) reset async_sync low(n)
    domain to_domain = falling(c2) reset async_sync low(n)
    sync to_domain { sync_level sample=src drive b=sample }
    sync from_domain { reg src:bit=0 next src=d drive a=src }
}";

fn build(p: &mut Project, top: &str, timing: &[(&str, &str)]) -> xumi::Result<Build> {
    let sources = BTreeMap::from([
        ("t".into(), top.into()),
        ("m".into(), LAYER.into()),
        ("l".into(), LEAF.into()),
    ]);
    p.build_with_timing(&sources, "t", &Default::default(), timing)
}

fn row(a: u32, b: u32, rst_n: u32) -> Values {
    [("clkA", a), ("clkB", b), ("rst_n", rst_n), ("data", 1)]
        .into_iter()
        .map(|(k, v)| (k.into(), v.into()))
        .collect()
}

#[test]
fn independent_release_and_old_source_sampling_survive_two_boundaries() {
    let build = build(&mut Project::default(), TOP, &[]).unwrap();
    let call = &build.root().design.instances[0];
    assert_eq!(call.domains["send_side"], "tx");
    assert_eq!(call.domains["receive"], "rx");
    let plan = build.simulation_plan().unwrap();
    assert_eq!(plan.interpreter().err().unwrap().code, "E_TARGET");
    let top = plan.design();
    let owner = |k: &str| {
        top.signals
            .iter()
            .find(|s| s.name == k)
            .unwrap()
            .domain
            .as_deref()
            .unwrap()
    };
    assert_eq!(owner("layer.leaf.sample"), "rx");
    assert_eq!(owner("layer.leaf.src"), "tx");
    let mut sim = plan.event_interpreter().unwrap();
    assert_eq!(sim.event(&row(0, 1, 1)).unwrap()["held"], None);
    assert_eq!(
        sim.event(&row(1, 0, 1)).unwrap_err().code,
        "E_UNINITIALIZED"
    );
    let mut event = |a, b, r, held: u32, seen: u32| {
        let observed = sim.event(&row(a, b, r)).unwrap();
        assert_eq!(observed["held"], Some(held.into()));
        assert_eq!(observed["seen"], Some(seen.into()));
    };
    event(0, 1, 0, 0, 0);
    event(1, 0, 1, 0, 0);
    event(1, 0, 0, 0, 0); // interrupt the initial release while stopped
    for _ in 0..2 {
        event(0, 1, 1, 0, 0);
        event(1, 0, 1, 0, 0);
    }
    event(0, 1, 1, 0, 0);
    event(1, 0, 1, 1, 0); // stage 1 must capture the old source
    event(1, 1, 1, 1, 0);
    event(1, 0, 1, 1, 0);
    event(1, 1, 1, 1, 0);
    event(1, 0, 1, 1, 1);
    event(1, 0, 0, 0, 0); // immediate assertion while both clocks are stopped
    for i in 1..=5 {
        let prev = u32::from(i > 3);
        event(0, 0, 1, prev, 0);
        event(1, 0, 1, u32::from(i >= 3), 0);
    }
    // The receiver is still held for two edges. Its level needs two more.
    for i in 1..=4 {
        event(1, 1, 1, 1, 0);
        event(1, 0, 1, 1, u32::from(i == 4));
    }
}

#[test]
fn unsafe_bindings_fail_at_the_parent_and_do_not_poison_the_valid_plan() {
    let mut p = Project::default();
    let first = build(&mut p, TOP, &[]).unwrap();
    for (old, new, code) in [
        ("w=clkA", "w=clkB", "E_CLOCK"),
        ("w=clkA", "w=!clkA", "E_CLOCK"),
        ("r=clkB", "r=clkA", "E_CLOCK"),
        ("low(rst_n)", "high(rst_n)", "E_RESET"),
        ("reset_n=rst_n", "reset_n=!rst_n", "E_RESET"),
        ("data:bit @tx", "data:bit @rx", "E_CDC"),
        ("held = layer.h", "held = layer.y", "E_CDC"),
        ("seen = layer.y", "seen = layer.h", "E_CDC"),
    ] {
        let err = build(&mut p, &TOP.replace(old, new), &[]).unwrap_err();
        assert_eq!(err.code, code, "{old} -> {new}: {err:?}");
        assert_eq!(err.source.as_deref(), Some("t"));
    }
    let next = build(&mut p, TOP, &[]).unwrap();
    assert!(std::ptr::eq(
        first.simulation_plan().unwrap(),
        next.simulation_plan().unwrap()
    ));
}

#[test]
fn each_clock_pin_checks_its_own_root_and_reports_its_own_conflict() {
    let board = (
        "board",
        "timing for Top { clock clkA = 10ns clock clkB = 25ns }",
    );
    let leaf = (
        "leaf",
        "timing for Top.layer.leaf { clock c2 = 25ns clock c1 = 10ns }",
    );
    let mut p = Project::default();
    let report = build(&mut p, TOP, &[board, leaf]).unwrap().timing_json();
    let clocks = report["clock_bindings"].as_array().unwrap();
    assert_eq!(clocks.len(), 4);
    for (instance, pin, root) in [
        ("Top.layer", "w", "clkA"),
        ("Top.layer", "r", "clkB"),
        ("Top.layer.leaf", "c1", "clkA"),
        ("Top.layer.leaf", "c2", "clkB"),
    ] {
        let item = clocks
            .iter()
            .find(|item| item["instance"] == instance && item["port"] == pin)
            .unwrap();
        assert_eq!(item["root_port"], root);
        assert_eq!(
            item["sources"].as_array().unwrap().len(),
            usize::from(instance.ends_with("leaf"))
        );
    }
    let bad = ("bad", "timing for Leaf { clock c2 = 10ns }");
    let err = build(&mut p, TOP, &[board, bad]).unwrap_err();
    assert_eq!(err.code, "E_TIMING_CONFLICT");
    assert!(err.message.contains("Top.layer.leaf.c2") && err.message.contains("Top.clkB"));
    let half = ("half", "timing for Top { clock clkA = 10ns }");
    let err = build(&mut p, TOP, &[half, leaf]).unwrap_err();
    assert_eq!(err.code, "E_TIMING_TARGET");
    let report = build(&mut p, TOP, &[half]).unwrap().timing_json();
    let clocks = report["clock_bindings"].as_array().unwrap();
    assert_eq!(clocks.len(), 2);
    assert!(clocks.iter().all(|c| c["root_port"] == "clkA"));
}

#[test]
fn opposite_edges_of_one_physical_input_are_two_domains_but_one_clock_pin() {
    let source = "module Parent(in osc:clock,in a:bit @fast,in b:bit @slow,
        out p:bit @fast,out q:bit @slow) {
        domain fast=rising(osc) reset none
        domain slow=falling(osc) reset none
        sync fast { inst pair=TwoPhases(clk=osc,a=a,b=b) drive p=pair.a_q }
        sync slow { drive q=pair.b_q }
    }";
    let files = BTreeMap::from([
        ("root".into(), source.into()),
        (
            "leaf".into(),
            include_str!("../examples/clocks/phases.xum").into(),
        ),
    ]);
    let build = Project::default()
        .build_with_timing(
            &files,
            "root",
            &Default::default(),
            &[("board", "timing for Parent { clock osc = 15ns }")],
        )
        .unwrap();
    let report = build.timing_json();
    assert_eq!(report["clock_bindings"].as_array().unwrap().len(), 1);
    let mut sim = build
        .simulation_plan()
        .unwrap()
        .event_interpreter()
        .unwrap();
    let mut tick = |clk: u32, a: u32, b: u32| {
        let input = [("osc", clk), ("a", a), ("b", b)]
            .into_iter()
            .map(|(k, v)| (k.into(), v.into()))
            .collect();
        let out = sim.event(&input).unwrap();
        (out["p"].clone(), out["q"].clone())
    };
    assert_eq!(tick(0, 0, 0), (None, None));
    assert_eq!(tick(1, 1, 0), (Some(1u32.into()), None));
    assert_eq!(tick(0, 0, 1), (Some(1u32.into()), Some(1u32.into())));
    assert_eq!(tick(1, 0, 0), (Some(0u32.into()), Some(1u32.into())));
}

#[test]
fn two_independent_child_clocks_cannot_collapse_onto_opposite_parent_phases() {
    let alias = TOP.replace("in clkB:clock,", "").replace("clkB", "clkA");
    let err = build(&mut Project::default(), &alias, &[]).unwrap_err();
    assert_eq!(err.code, "E_CLOCK");
    assert!(err.message.contains("distinct"));
}

#[test]
fn registered_feedback_is_legal_but_nested_combinational_feedback_is_not() {
    let top = TOP.replace("x=data", "x=layer.h");
    let mut p = Project::default();
    build(&mut p, &top, &[]).unwrap().simulation_plan().unwrap();
    let mut files = BTreeMap::from([
        ("t".into(), top),
        ("m".into(), LAYER.into()),
        ("l".into(), LEAF.replace("drive a=src", "drive a=d")),
    ]);
    let err = p.build(&files, "t", &Default::default()).unwrap_err();
    assert_eq!(err.code, "E_COMB_LOOP");
    for pin in ["layer.h", "leaf.a", "leaf.d"] {
        assert!(err.message.contains(pin), "{err:?}");
    }
    files.insert("l".into(), LEAF.into());
    let restored = p.build(&files, "t", &Default::default()).unwrap();
    assert!(restored.rebuilt.is_empty());
}

#[test]
fn a_single_state_with_two_active_edges_or_a_latch_is_not_a_clocked_child() {
    let top = "module Parent(in c:clock,in d:bit @local,out v:bit @local) {
        domain local=rising(c) reset none
        sync local { inst child=Cell(clk=c,d=d) drive v=child.q }
    }";
    for child in [
        "module Cell(in clk:clock,in d:bit @dom,out q:bit @dom) {
             domain dom=both(clk) reset none
             sync dom { reg value:bit next value=d drive q=value }
        }",
        "module Cell(in clk:clock,in d:bit,out q:bit) { latch high(clk) { follow q=d } }",
    ] {
        let files = BTreeMap::from([("t".into(), top.into()), ("c".into(), child.into())]);
        let err = Project::default()
            .build(&files, "t", &Default::default())
            .unwrap_err();
        assert_eq!(err.code, "E_DOMAIN", "{err:?}");
    }
}
