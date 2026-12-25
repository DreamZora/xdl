//! Sharing must be observable even when each instance starts with fresh state.
use std::{collections::BTreeMap, ptr};
use xdl::{project::Project, sim::Values};

const COUNTER: &str = include_str!("../examples/counter/next.xdl");

fn sources() -> BTreeMap<String, String> {
    [
        ("counter", COUNTER),
        ("lane", include_str!("../examples/hierarchy/Lane.xdl")),
        ("other", "module Other(in x:bit,out y:bit){drive y=!x}"),
        (
            "top",
            "module Bank(in c:clock, in r:reset, in run:bit,
            out a:uint[2], out b:uint[2], out w:uint[3], out y:bit){
            sync rising(c) reset high(r){
                inst left=Lane[W=2](clk=c,rst=r,run=run)
                inst right=Lane[W=2](clk=c,rst=r,run=!run)
                inst wide=Lane[W=3](clk=c,rst=r,run=run)
                inst other=Other(x=run)
                drive a=left.data
                drive b=right.data
                drive w=wide.data
                drive y=other.y
            }
        }",
        ),
    ]
    .into_iter()
    .map(|(k, v)| (k.into(), v.into()))
    .collect()
}

fn pins<const N: usize>(pairs: [(&str, u32); N]) -> Values {
    pairs
        .into_iter()
        .map(|(k, v)| (k.into(), v.into()))
        .collect()
}

#[test]
fn same_specialization_shares_code_but_not_initialization_or_registers() {
    let build = Project::default()
        .build(&sources(), "top", &Default::default())
        .unwrap();
    let lane = |i: usize| {
        build
            .specialization_plan(&build.root().design.instances[i].definition)
            .unwrap()
    };
    assert!(ptr::eq(lane(0), lane(1)));
    assert!(!ptr::eq(lane(0), lane(2)));
    assert_eq!(lane(0).design().module, "Lane");
    let mut a = lane(0).interpreter().unwrap();
    let mut b = lane(1).interpreter().unwrap();
    let mut wide = lane(2).interpreter().unwrap();
    let row = |rst, run| pins([("rst", rst), ("run", run)]);
    a.step(&row(1, 0)).unwrap();
    assert_eq!(b.step(&row(0, 1)).unwrap_err().code, "E_UNINITIALIZED");
    b.step(&row(1, 0)).unwrap();
    wide.step(&row(1, 0)).unwrap();
    for i in 1..=8u32 {
        assert_eq!(a.step(&row(0, 1)).unwrap().after, pins([("data", i % 4)]));
        assert_eq!(
            b.step(&row(0, i % 2)).unwrap().after,
            pins([("data", i.div_ceil(2) % 4)])
        );
        assert_eq!(
            wide.step(&row(0, 1)).unwrap().after,
            pins([("data", i % 8)])
        );
    }
}

#[test]
fn changing_a_leaf_replaces_its_callers_and_preserves_other_plans() {
    let mut project = Project::default();
    let mut src = sources();
    let params = Default::default();
    let old = project.build(&src, "top", &params).unwrap();
    let root = old.simulation_plan().unwrap();
    let other = &old.root().design.instances[3].definition;
    let untouched = old.specialization_plan(other).unwrap();
    let lane = old.specialization_plan("Lane$W$2").unwrap();
    src.insert("counter".into(), COUNTER.replace("count +% 1", "missing"));
    assert_eq!(
        project.build(&src, "top", &params).unwrap_err().code,
        "E_NAME"
    );
    src.insert("counter".into(), COUNTER.into());
    let fixed = project.build(&src, "top", &params).unwrap();
    assert!(ptr::eq(root, fixed.simulation_plan().unwrap()));
    src.insert(
        "counter".into(),
        COUNTER.replace("count +% 1", "count +% 2"),
    );
    let new = project.build(&src, "top", &params).unwrap();
    let cold = Project::default().build(&src, "top", &params).unwrap();
    assert!(!ptr::eq(root, new.simulation_plan().unwrap()));
    assert!(!ptr::eq(lane, new.specialization_plan("Lane$W$2").unwrap()));
    assert!(ptr::eq(untouched, new.specialization_plan(other).unwrap()));
    // The original snapshot must remain runnable after the edit.
    for (build, step) in [(&new, 2), (&cold, 2), (&old, 1)] {
        let mut sim = build.simulation_plan().unwrap().interpreter().unwrap();
        let input = |r, run| pins([("r", r), ("run", run)]);
        sim.step(&input(1, 0)).unwrap();
        for (run, a, b, y) in [(1, step, 0, 0), (0, step, step, 1)] {
            assert_eq!(
                sim.step(&input(0, run)).unwrap().after,
                pins([("a", a), ("b", b), ("w", step), ("y", y)])
            );
        }
    }
}

#[test]
fn explicit_replays_have_independent_clocks_and_unknown_masks() {
    let files = BTreeMap::from([(
        "top".into(),
        include_str!("../examples/clocks/phases.xdl").into(),
    )]);
    let build = Project::default()
        .build(&files, "top", &Default::default())
        .unwrap();
    let plan = build.simulation_plan().unwrap();
    assert!(matches!(plan.interpreter(),Err(e) if e.code=="E_TARGET"));
    let mut first = plan.event_interpreter().unwrap();
    let mut second = plan.event_interpreter().unwrap();
    let row = |clk| pins([("clk", clk), ("a", 1), ("b", 0)]);
    assert_eq!(first.event_slots(&row(0)).unwrap(), &[None, None]);
    assert_eq!(second.event_slots(&row(1)).unwrap(), &[None, None]);
    assert_eq!(
        first.event_slots(&row(1)).unwrap(),
        &[Some(1u32.into()), None]
    );
    assert_eq!(
        second.event_slots(&row(0)).unwrap(),
        &[None, Some(0u32.into())]
    );
}
