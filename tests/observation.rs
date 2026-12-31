use num_bigint::BigUint;
use xumi::ir::Role;
use xumi::sim::{EventInterpreter, Interpreter, Values};

#[test]
fn snapshots_follow_ir_ids_and_never_substitute_new_state_for_the_old() {
    let d = xumi::compile(
        "capture.xum",
        "module Pair(in c:clock,in rst:bit,in x:uint[129],out q:uint[129]){
          sync rising(c) reset high(rst) {
            reg a:uint[129]=0 reg b:uint[129]=1
            next a=x next b=a drive q=b
          }
        }",
        &Values::new(),
    )
    .unwrap();
    let idx = |name: &str| d.signals.iter().position(|s| s.name == name).unwrap();
    let Role::Reg { next, .. } = d.signals[idx("b")].role else {
        unreachable!()
    };
    let mut sim = Interpreter::new(&d).unwrap();
    let mut pins = Values::from([("rst".into(), 1u32.into()), ("x".into(), BigUint::ZERO)]);
    assert!(sim.step_snapshot(&pins).unwrap().0.is_none());
    let wide: BigUint = BigUint::from(1u32) << 128;
    pins.insert("rst".into(), BigUint::ZERO);
    pins.insert("x".into(), wide.clone());
    let (before, after) = sim.step_snapshot(&pins).unwrap();
    assert_eq!(before.unwrap().signals[idx("q")].value, 1u32.into());
    assert_eq!(after.signals[idx("q")].value, BigUint::ZERO);
    assert_eq!(after.signals[idx("a")].value, wide);
    assert_eq!(after.nodes[next].value, wide);
    assert_eq!(sim.step(&pins).unwrap().after["q"], wide);
}

#[test]
fn event_snapshots_preserve_partial_knowledge_and_unobserved_clock_changes() {
    let d = xumi::compile(
        "lanes.xum",
        include_str!("../experiments/stage161/lanes.xum"),
        &Values::new(),
    )
    .unwrap();
    let idx = |name: &str| d.signals.iter().position(|s| s.name == name).unwrap();
    let mut sim = EventInterpreter::new(&d).unwrap();
    for (n, line) in include_str!("../experiments/stage161/lanes.jsonl")
        .lines()
        .enumerate()
    {
        let row: serde_json::Value = serde_json::from_str(line).unwrap();
        let pins: Values = row["inputs"]
            .as_object()
            .unwrap()
            .iter()
            .map(|(k, v)| (k.clone(), v.as_u64().unwrap().into()))
            .collect();
        let (before, after) = sim.event_snapshot(&pins).unwrap();
        assert_eq!(after.signals[idx("w")].value, pins["w"]);
        assert_eq!(after.signals[idx("r")].value, pins["r"]);
        let (v, k) = match n + 1 {
            1 => (0u32, 0u32),
            2..=4 => (0, 255),
            5..=7 => (160, 240),
            _ => (165, 255),
        };
        for pin in ["sampled", "q", "choose"] {
            let word = &after.signals[idx(pin)];
            assert_eq!((&word.value, &word.known), (&v.into(), &k.into()));
        }
        if n == 7 {
            assert_eq!(before.signals[idx("q")].known, 240u32.into());
        }
    }
}
