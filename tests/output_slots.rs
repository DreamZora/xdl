//! Slot indices follow declared ports. Legacy snapshots must remain independent.
use num_bigint::BigUint;
use num_traits::One;
use std::collections::BTreeMap;
use xumi::{
    compile,
    project::Project,
    sim::{EventInterpreter, Interpreter, Values},
};

fn pins(pairs: &[(&str, u32)]) -> Values {
    pairs
        .iter()
        .map(|&(k, v)| (k.to_owned(), v.into()))
        .collect()
}

#[test]
fn wide_slots_follow_declarations_not_names_or_drive_order() {
    let d = compile(
        "wide.xum",
        "module Wide(in x:uint[257], out z:uint[257], out a:bit, out m:uint[257]){
            drive m=x
            drive z=x -% 1
            drive a=bit_at(x,256)
        }",
        &Default::default(),
    )
    .unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    assert_eq!(sim.outputs().len(), 3);
    let ports: Vec<_> = sim.outputs().map(|s| s.name.as_str()).collect();
    assert_eq!(ports, ["z", "a", "m"]);
    let mut before = [7u32, 8, 9].map(BigUint::from);
    let mut after = before.clone();
    let top = BigUint::one() << 256usize;
    let mut inputs = Values::from([("x".to_owned(), top.clone())]);
    assert!(!sim.step_into(&inputs, &mut before, &mut after).unwrap());
    assert_eq!(after, [&top - 1u32, BigUint::one(), top]);
    *inputs.get_mut("x").unwrap() = BigUint::ZERO;
    assert!(!sim.step_into(&inputs, &mut before, &mut after).unwrap());
    assert_eq!(
        after,
        [
            (BigUint::one() << 257usize) - 1u32,
            BigUint::ZERO,
            BigUint::ZERO
        ]
    );
    assert_eq!(before, [7u32, 8, 9].map(BigUint::from));
}

#[test]
fn rejected_rows_preserve_slots_and_state() {
    let d = compile(
        "toggle.xum",
        "module Toggle(in c:clock,in r:bit,out q:bit){
            sync rising(c) reset high(r){reg v:bit=0 next v=!v drive q=v}
        }",
        &Default::default(),
    )
    .unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    let run = pins(&[("r", 0)]);
    let mut before = [7u32, 8].map(BigUint::from);
    let mut after = [9u32, 10].map(BigUint::from);
    assert_eq!(
        sim.step_into(&run, &mut before[..1], &mut after[..1])
            .unwrap_err()
            .code,
        "E_UNINITIALIZED"
    );
    assert_eq!(before[0], BigUint::from(7u32));
    assert_eq!(after[0], BigUint::from(9u32));
    let reset = pins(&[("r", 1)]);
    assert!(!sim
        .step_into(&reset, &mut before[..1], &mut after[..1])
        .unwrap());
    assert_eq!(before[0], BigUint::from(7u32));
    assert_eq!(after[0], BigUint::ZERO);

    for (b, a, input) in [
        (1, 0, run.clone()),
        (1, 2, run.clone()),
        (0, 1, run.clone()),
        (2, 1, run.clone()),
        (1, 1, Values::new()),
        (1, 1, pins(&[("r", 2)])),
    ] {
        let err = sim
            .step_into(&input, &mut before[..b], &mut after[..a])
            .unwrap_err();
        assert_eq!(err.code, "E_VECTOR");
        assert_eq!(before, [7u32, 8].map(BigUint::from));
        assert_eq!(after, [0u32, 10].map(BigUint::from));
        // A mistaken update on any one call is observable before the next error.
        let s = sim.step(&reset).unwrap();
        assert_eq!(s.before, Some(pins(&[("q", 0)])));
    }
}

#[test]
fn two_full_fifos_sample_this_rows_ready_and_reset_together() {
    let sources = BTreeMap::from([
        (
            "Pipe.xum".into(),
            include_str!("../experiments/hierarchy_probe/Pipe.xum").into(),
        ),
        (
            "Fifo2.xum".into(),
            include_str!("../examples/fifo2/next.xum").into(),
        ),
    ]);
    let d = Project::default()
        .build(&sources, "Pipe.xum", &Default::default())
        .unwrap()
        .simulation_design()
        .unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    let names: Vec<_> = sim.outputs().map(|s| s.name.as_str()).collect();
    assert_eq!(names, ["ready_in", "valid_out", "data_out"]);
    let input = |rst, data, ready| {
        pins(&[
            ("rst", rst),
            ("valid_in", 1),
            ("data_in", data),
            ("ready_out", ready),
        ])
    };
    let reset = sim.step(&input(1, 0, 0)).unwrap();
    assert_eq!(reset.before, None);
    let mut before = [0u32; 3].map(BigUint::from);
    let mut after = before.clone();
    for (rst, data, ready, old, new) in [
        (0, 10, 0, [1u32, 0, 0], [1u32, 0, 0]),
        (0, 20, 0, [1, 0, 0], [1, 1, 10]),
        (0, 30, 0, [1, 1, 10], [1, 1, 10]),
        (0, 40, 0, [1, 1, 10], [0, 1, 10]),
        (0, 50, 0, [0, 1, 10], [0, 1, 10]),
        (0, 50, 1, [1, 1, 10], [1, 1, 20]),
        (1, 60, 0, [0, 1, 20], [1, 0, 0]),
    ] {
        assert!(sim
            .step_into(&input(rst, data, ready), &mut before, &mut after)
            .unwrap());
        assert_eq!(before, old.map(BigUint::from));
        assert_eq!(after, new.map(BigUint::from));
    }
    let empty = pins(&[("ready_in", 1), ("valid_out", 0), ("data_out", 0)]);
    assert_eq!(reset.after, empty);
    assert_eq!(sim.step(&input(0, 99, 0)).unwrap().before, Some(empty));
}

#[test]
fn explicit_events_keep_unknowns_and_failed_edges_in_port_order() {
    let d = compile(
        "word.xum",
        "module Word(in c:clock,in d:bit @r,out z:bit @r,out a:bit @r){
            domain r=rising(c) reset none
            sync r { reg word:uint[2] next word=cat(bit_at(word,0),d)
                drive a=bit_at(word,1) drive z=bit_at(word,0) }
        }",
        &Default::default(),
    )
    .unwrap();
    let mut sim = EventInterpreter::new(&d).unwrap();
    let names: Vec<_> = sim.outputs().map(|s| s.name.as_str()).collect();
    assert_eq!(names, ["z", "a"]);
    let row = |c, d| pins(&[("c", c), ("d", d)]);
    assert_eq!(sim.event_slots(&row(0, 1)).unwrap(), &[None, None]);
    assert_eq!(sim.event_slots(&row(1, 2)).unwrap_err().code, "E_VECTOR");
    assert_eq!(
        sim.event_slots(&row(1, 1)).unwrap(),
        &[Some(BigUint::one()), None]
    );
    let saved = sim.event(&row(0, 0)).unwrap();
    assert_eq!(
        sim.event_slots(&row(1, 0)).unwrap(),
        &[Some(BigUint::ZERO), Some(BigUint::one())]
    );
    assert_eq!(saved["z"], Some(BigUint::one()));
    assert_eq!(saved["a"], None);
}

#[test]
fn latch_hold_survives_switches_between_interfaces() {
    let d = compile(
        "latch.xum",
        include_str!("../examples/clocks/high.xum"),
        &Default::default(),
    )
    .unwrap();
    let mut sim = EventInterpreter::new(&d).unwrap();
    let row = |gate, d| pins(&[("gate", gate), ("d", d)]);
    assert_eq!(sim.event_slots(&row(0, 1)).unwrap(), &[None]);
    let open = sim.event(&row(1, 1)).unwrap();
    assert_eq!(
        sim.event_slots(&row(0, 0)).unwrap(),
        &[Some(BigUint::one())]
    );
    assert_eq!(sim.event_slots(&row(1, 0)).unwrap(), &[Some(BigUint::ZERO)]);
    assert_eq!(sim.event(&row(0, 1)).unwrap()["q"], Some(BigUint::ZERO));
    assert_eq!(open["q"], Some(BigUint::one()));
}
