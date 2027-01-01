use super::{pnr::Incoming, solve_with_report, Decisions, PinMap};
use crate::fabric::{description, pir::Synthesis, profile::Profile, synth};
use serde_json::{json, Value};
use std::cell::Cell;

thread_local! {
    pub(super) static READS: Cell<usize> = const { Cell::new(0) };
}

const DEVICE: &str = include_str!("../../../experiments/stage188/pressure/device.toml");
const SOURCE: &str = include_str!("../../../experiments/stage188/pressure.xum");

fn pads() -> PinMap {
    let board: Value =
        serde_json::from_str(include_str!("../../../experiments/stage188/pins.json")).unwrap();
    serde_json::from_value(board["pins"].clone()).unwrap()
}

#[test]
fn selection_and_winner_verification_read_the_physical_rules_once() {
    let desc = description::compile(DEVICE).unwrap();
    let compilation =
        crate::compile_with_timing("pressure.xum", SOURCE, &Default::default(), &[]).unwrap();
    let view = Synthesis {
        design: &compilation.design,
        timing: &compilation.timing,
    };
    assert!(
        synth::alternatives(view.design, &desc.device)
            .unwrap()
            .len()
            > 1
    );
    READS.set(0);
    crate::fabric::timing::PREPARATIONS.set(0);
    let winner = view
        .run(&desc, &pads(), 1, Some(Profile::Balanced2))
        .unwrap();
    assert_eq!(winner.image, [0x6f]);
    assert_eq!(crate::fabric::timing::PREPARATIONS.get(), 1);
    assert_eq!(READS.get(), 1);
}

#[test]
fn the_same_rules_recheck_the_actual_bits_and_reject_another_graph() {
    // The unused branch conducts only for the second location with row 0
    // set. Moving back to the first location or clearing that row repairs it.
    let mut raw = DEVICE
        .replace("A = 2", "A = 3")
        .replace("\"q_pad\"]", "\"q_pad\", \"side\"]");
    raw.push_str(
        r#"
[[switches]]
name = "spill"
from = "a_pad"
to = "side"
writes = [{bit=7, value=true}, {bit=0, value=true}]
claims = {A=2}
"#,
    );
    let desc = description::compile(&raw).unwrap();
    let other = description::compile(&raw).unwrap();
    let device = &desc.device;
    let graph = &desc.graph;
    let index = Incoming::new(graph);
    let pins = pads();
    let design = crate::compile("pressure.xum", SOURCE, &Default::default()).unwrap();
    let c = synth::synthesize(&design, device).unwrap();
    let mut edited = c.clone();
    edited
        .cells
        .iter_mut()
        .find(|cell| cell.kind == "lut")
        .unwrap()
        .params[0] = 1;
    let fresh = solve_with_report(&c, device, graph, &pins, &desc.bindings, 1).unwrap();
    READS.set(0);
    let decisions = Decisions::new(device, graph, &desc.bindings).unwrap();
    assert_eq!(decisions.pools()["A"], 3);
    let mut trials = super::Trials::default();
    assert!(decisions
        .solve_indexed(&c, &pins, 1, &Incoming::new(&other.graph), &mut trials)
        .unwrap_err()
        .contains("different graph"));
    assert!(decisions
        .solve_indexed(&c, &PinMap::new(), 1, &index, &mut trials)
        .unwrap_err()
        .contains("missing pad"));
    let check = |c, layout| {
        let bits = device.configure_indexed(graph, c, &pins, layout, &index)?;
        decisions.verify_bits(c, layout, &bits)
    };
    let first = &fresh.layouts[0];
    let second = &fresh.layouts[1];
    assert_eq!(check(&c, first).unwrap()["A"], 3);
    assert_eq!(check(&c, second).unwrap()["A"], 2);
    assert!(check(&edited, second)
        .unwrap_err()
        .contains("spill: pool A"));
    assert_eq!(check(&edited, first).unwrap()["A"], 3);
    let moved = decisions
        .solve_indexed(&edited, &pins, 1, &index, &mut trials)
        .unwrap();
    assert_eq!(moved.layouts.len(), 1);
    assert_eq!(moved.layouts[0].sites, first.sites);
    let restored = decisions
        .solve_indexed(&c, &pins, 1, &index, &mut trials)
        .unwrap();
    assert_eq!(restored.conflicts, fresh.conflicts);
    assert_eq!(restored.layouts.len(), fresh.layouts.len());
    for (a, b) in restored.layouts.iter().zip(&fresh.layouts) {
        assert_eq!(a.sites, b.sites);
        assert_eq!(a.routes, b.routes);
    }
    assert_eq!(READS.get(), 1);
    let mut bad = desc.bindings.clone();
    bad["switches"].as_array_mut().unwrap().last_mut().unwrap()["to"] = json!(0);
    assert!(Decisions::new(device, graph, &bad).is_err());
    bad = desc.bindings.clone();
    bad["sites"][0]["name"] = json!("elsewhere");
    assert!(Decisions::new(device, graph, &bad).is_err());
    bad = desc.bindings.clone();
    bad["switches"][0]["claims"]["A"] = json!(2);
    assert!(Decisions::new(device, graph, &bad).is_err());
}
