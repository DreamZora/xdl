//! Regression cases where an alias denotes an old state, not a writable slot.
use std::collections::BTreeMap;
use xumi::{
    compile,
    project::Project,
    sim::{EventInterpreter, Interpreter, Values},
};

fn pins<const N: usize>(pairs: [(&str, u32); N]) -> Values {
    pairs
        .into_iter()
        .map(|(k, v)| (k.into(), v.into()))
        .collect()
}

#[test]
fn direct_and_chained_aliases_rotate_without_any_arithmetic_nodes() {
    let d = compile(
        "rotate.xum",
        "module Rotate(out z:uint[3], in c:clock, in spare:bit,
        out a:uint[3], in r:bit, out b:uint[3], out copy:uint[3]) {
        sync rising(c) reset high(r) {
            reg first:uint[3]=1
            reg second:uint[3]=2
            reg third:uint[3]=4
            let wire1=first
            let wire2=wire1
            next first=second
            next second=third
            next third=wire2
            drive z=first
            drive a=second
            drive b=third
            drive copy=wire2
        }
    }",
        &Default::default(),
    )
    .unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    let mut before = [0u32; 4].map(Into::into);
    let mut after = before.clone();
    let mut old = None;
    for (r, expected) in [
        (1, [1u32, 2, 4, 1]),
        (0, [2, 4, 1, 2]),
        (0, [4, 1, 2, 4]),
        (1, [1, 2, 4, 1]),
    ] {
        // An unused port still belongs to the interface. Reject before writing.
        let invalid = pins([("r", r)]);
        assert_eq!(sim.step(&invalid).unwrap_err().code, "E_VECTOR");
        let row = pins([("r", r), ("spare", 1)]);
        let present = sim.step_into(&row, &mut before, &mut after).unwrap();
        assert_eq!(present.then_some(&before), old.as_ref());
        assert_eq!(after, expected.map(Into::into));
        old = Some(after.clone());
    }
}

#[test]
fn sibling_feedback_replays_independently_even_when_a_shared_leaf_changes() {
    let mut sources = BTreeMap::from([
        (
            "ring".into(),
            "module Ring(in clk:clock,in rst:bit,out a:bit,out b:bit,out p:bit){
            sync rising(clk) reset high(rst) {
                reg parent:bit=1
                inst left=Cell(c=clk,r=rst,d=right.q)
                inst right=Cell(c=clk,r=rst,d=parent)
                next parent=left.q
                drive a=left.q
                drive b=right.q
                drive p=parent
            }
        }"
            .into(),
        ),
        (
            "cell".into(),
            "module Cell(in c:clock,in r:bit,in d:bit,out q:bit){
            sync rising(c) reset high(r) {
                reg s:bit=0
                next s=d
                drive q=s
            }
        }"
            .to_owned(),
        ),
    ]);
    let mut project = Project::default();
    let mut build = |src: &_| {
        let b = project.build(src, "ring", &Default::default()).unwrap();
        assert_eq!(b.definitions.len(), 2);
        b.simulation_design().unwrap()
    };
    let first = build(&sources);
    let reused = build(&sources);
    let leaf = sources.get_mut("cell").unwrap();
    *leaf = leaf.replace("next s=d", "next s=!d");
    let edited = build(&sources);
    let inputs = |r| pins([("rst", r)]);
    let outputs = |[a, b, p]: [u32; 3]| pins([("a", a), ("b", b), ("p", p)]);
    for (design, expected) in [
        (&first, [[0, 0, 1], [0, 1, 0], [1, 0, 0], [0, 0, 1]]),
        (&edited, [[0, 0, 1], [1, 0, 0], [1, 1, 1], [0, 0, 1]]),
        (&reused, [[0, 0, 1], [0, 1, 0], [1, 0, 0], [0, 0, 1]]),
    ] {
        let mut sim = Interpreter::new(design).unwrap();
        assert_eq!(sim.step(&inputs(0)).unwrap_err().code, "E_UNINITIALIZED");
        let mut before = None;
        for (r, row) in [1, 0, 0, 0].into_iter().zip(expected) {
            let sample = sim.step(&inputs(r)).unwrap();
            assert_eq!(sample.before, before);
            assert_eq!(sample.after, outputs(row));
            before = Some(outputs(row));
        }
    }
}

#[test]
fn coincident_edges_preserve_unknowns_and_sample_before_source_reset() {
    let d = compile(
        "bridge.xum",
        "module Bridge(in a:clock,out x:bit @src,in b:clock,
        in r:reset,out y:bit @dst,in d:bit @src,out z:bit @dst){
        domain src=rising(a) reset sync high(r)
        domain dst=falling(b) reset none
        sync src { reg held:bit=0 next held=d drive x=held }
        sync dst {
            reg delayed:bit
            sync_level q=held
            let alias=q
            next delayed=alias
            drive y=q
            drive z=delayed
        }
    }",
        &Default::default(),
    )
    .unwrap();
    let mut sim = EventInterpreter::new(&d).unwrap();
    let row = |a, b, r, d| pins([("a", a), ("b", b), ("r", r), ("d", d)]);
    let idle = row(0, 1, 0, 0);
    let x = || None;
    let zero = || Some(0u32.into());
    let one = || Some(1u32.into());
    assert_eq!(sim.event_slots(&idle).unwrap(), &[x(), x(), x()]);
    for (r, d, expected) in [
        (0, 1, [one(), x(), x()]),
        (1, 1, [zero(), x(), x()]),
        (0, 0, [zero(), one(), x()]),
        (0, 1, [one(), zero(), one()]),
    ] {
        assert_eq!(sim.event(&row(1, 0, r, 2)).unwrap_err().code, "E_VECTOR");
        assert_eq!(sim.event_slots(&row(1, 0, r, d)).unwrap(), expected);
        assert_eq!(sim.event_slots(&idle).unwrap(), expected);
    }
}
