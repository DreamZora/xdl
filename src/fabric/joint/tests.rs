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

#[test]
fn saturated_search_spends_the_same_budget_on_different_parallel_arcs() {
    use std::fmt::Write;
    let source = "module relay(in a:bit, in clk:clock, out q:bit) {
        timing { clock clk = period(1000ps) }
        drive q = a
    }";
    let top = crate::compile_with_timing("relay.xum", source, &Default::default(), &[]).unwrap();
    let pins: PinMap = [
        ("a".into(), "1".into()),
        ("q".into(), "2".into()),
        ("clk".into(), "3".into()),
    ]
    .into();
    for reverse in [false, true] {
        let wires = (1..13)
            .map(|i| format!("'w{i}'"))
            .collect::<Vec<_>>()
            .join(",");
        let base = include_str!("../../../experiments/stage188/selector.toml");
        let mut raw = base
            .split_once("[scenarios.corners.nominal.switches]")
            .unwrap()
            .0
            .replace("bits = 16", "bits = 32")
            .replace("source=[0,2]", "source=[0,4]")
            .replace("wires = [", &format!("wires = [{wires},"));
        let mut delays = String::from("[scenarios.corners.nominal.switches]\n");
        for i in 0..13 {
            let from = if i == 0 { "a".into() } else { format!("w{i}") };
            let to = if i == 12 {
                "q".into()
            } else {
                format!("w{}", i + 1)
            };
            for j in [usize::from(reverse), usize::from(!reverse)] {
                let bit = i * 2 + j;
                let (amount, delay) = if bit == 25 { (20, 10) } else { (1, 50) };
                writeln!(
                    raw,
                    r#"
[[switches]]
name = "s{bit}"
from = "{from}"
to = "{to}"
claims = {{tracks={amount}}}
writes = [{{bit={bit},value=true}}]"#
                )
                .unwrap();
                writeln!(delays, "s{bit} = [5,{delay}]").unwrap();
            }
        }
        raw.push_str(&delays);
        let desc = description::compile(&raw).unwrap();
        let dev = &desc.device;
        let c = synth::synthesize(&top.design, dev).unwrap();
        let index = Incoming::new(&desc.graph);
        let rules = Decisions::new(dev, &desc.graph, &desc.bindings).unwrap();
        let timing = crate::fabric::timing::Prepared::read(&desc.bindings).unwrap();
        for (profile, fast) in [
            (None, reverse),
            (Some(Profile::Area3), false),
            (Some(Profile::Timing3), true),
        ] {
            let mut work = super::Trials::default();
            if let Some(opt) = profile {
                work.prioritize(&rules, &index, opt, &timing, &top.timing);
            }
            let report = rules
                .solve_indexed(&c, &pins, 1, &index, &mut work)
                .unwrap();
            assert!(!report.exhaustive);
            assert_eq!(report.layouts.len(), 4096);
            assert_eq!(work.edge, 8191);
            let mut choices = std::collections::BTreeSet::new();
            for layout in report.layouts {
                let bits = dev.configure(&desc.graph, &c, &pins, &layout).unwrap();
                assert_eq!(bits[25], u8::from(fast));
                assert!(bits[..26]
                    .as_chunks::<2>()
                    .0
                    .iter()
                    .all(|pair| pair[0] + pair[1] == 1));
                assert_eq!(&bits[26..], &[0; 6]);
                let occupied = rules.verify_bits(&c, &layout, &bits).unwrap();
                assert_eq!(occupied["tracks"], if fast { 32 } else { 13 });
                assert!(choices.insert(bits));
            }
        }
    }
}

#[test]
fn adding_inactive_frame_columns_must_not_lose_the_only_routable_pair() {
    let original = include_str!("../../../experiments/stage194/targets/xc7-transfer/device.toml");
    let full = include_str!("../../../experiments/stage194/targets/xc7-bank/device.toml");
    let board: Value = serde_json::from_str(include_str!(
        "../../../experiments/stage194/targets/xc7-transfer/pins.json"
    ))
    .unwrap();
    let pins: PinMap = serde_json::from_value(board["pins"].clone()).unwrap();
    let source = include_str!("../../../experiments/stage194/targets/xc7-transfer/key_filter.xum");
    let top =
        crate::compile_with_timing("key_filter.xum", source, &Default::default(), &[]).unwrap();
    let view = Synthesis {
        design: &top.design,
        timing: &top.timing,
    };
    let run = |text: &str| view.run(&description::compile(text).unwrap(), &pins, 1, None);
    let local = run(original).unwrap();
    let cut: String = full
        .lines()
        .filter(|line| !line.contains("name=\"INT_L.IMUX_L0.LOGIC_OUTS_L12\""))
        .collect::<Vec<_>>()
        .join("\n");
    assert!(run(&cut).is_err());
    let complete = run(full).unwrap();
    assert_eq!(complete.layout.sites, local.layout.sites);
    assert_eq!(complete.layout.routes, local.layout.routes);
    assert_eq!(complete.image.len(), 2189680);
    assert_eq!(&complete.image[1189376..1197456], &local.image[..8080]);
}
