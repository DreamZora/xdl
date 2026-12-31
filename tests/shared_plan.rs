//! Sharing must be observable even when each instance starts with fresh state.
use std::{collections::BTreeMap, ptr};
use xumi::{project::Project, sim::Values};

const COUNTER: &str = include_str!("../examples/counter/next.xum");

fn sources() -> BTreeMap<String, String> {
    [
        ("counter", COUNTER),
        ("lane", include_str!("../examples/hierarchy/Lane.xum")),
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
        include_str!("../examples/clocks/phases.xum").into(),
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

#[test]
fn expansion_errors_use_the_current_exported_name() {
    let files = BTreeMap::from([
        (
            "leaf".into(),
            "module Leaf(in x:bit,out y:bit){ drive y=x }".into(),
        ),
        (
            "wide".into(),
            "module Wide[W:pos=2](in x:bit,out y:bit,out ignored:uint[1048577]){
            inst u=Leaf(x=x)
            drive y=u.y
            drive ignored=0
        }"
            .into(),
        ),
        (
            "top".into(),
            "module Top(in x:bit,out y:bit){
            inst u=Wide[W=2](x=x)
            drive y=u.y
        }"
            .into(),
        ),
    ]);
    let mut project = Project::default();
    let args = Default::default();
    let top = project.build(&files, "top", &args).unwrap();
    let child = top.specialization_plan("Wide$W$2").unwrap_err();
    assert!(child.message.contains("Wide$W$2"));
    let hot = project.build(&files, "wide", &args).unwrap();
    assert!(ptr::eq(&*top.definitions["Wide$W$2"], hot.root()));
    let cold = Project::default().build(&files, "wide", &args).unwrap();
    let expected = cold.simulation_plan().unwrap_err();
    let actual = hot.simulation_plan().unwrap_err();
    assert_eq!(actual.code, "E_TARGET");
    assert_eq!(actual.source, expected.source);
    assert_eq!(actual.at, expected.at);
    assert_eq!(actual.message, expected.message);
}

#[test]
fn unsupported_synchronizer_is_reported_before_instruction_lowering() {
    let files = BTreeMap::from([(
        "top".into(),
        "module P(in c:clock,in r:reset,in a:bit @async,out q:uint[1048577] @d){
        domain d=rising(c) reset sync high(r)
        sync d {
            sync_level v=a
            drive q=0
        }
    }"
        .into(),
    )]);
    let build = Project::default()
        .build(&files, "top", &Default::default())
        .unwrap();
    let plan = build.simulation_plan().unwrap();
    let error = plan.interpreter().err().unwrap();
    assert_eq!(error.code, "E_TARGET");
    assert_eq!(error.at.line, 4);
}

#[test]
fn sixty_four_independent_lanes_agree_with_a_single_connected_bank() {
    use std::fmt::Write;
    let mut files = sources();
    let mut ports = String::new();
    let mut body = String::new();
    let mut drives = String::new();
    for i in 0..64 {
        let width = 6 + i % 2;
        write!(ports, ",out q{i}:uint[{width}]").unwrap();
        writeln!(
            body,
            "inst u{i}=Lane[W={width}](clk=c,rst=r,run=bit_at(en,{i}))"
        )
        .unwrap();
        writeln!(drives, "drive q{i}=u{i}.data").unwrap();
    }
    files.insert(
        "top".into(),
        format!(
            "module Bank(in c:clock,in r:reset,in en:uint[64]{ports}){{
            sync rising(c) reset high(r){{ {body} {drives} }}
        }}"
        ),
    );
    let build = Project::default()
        .build(&files, "top", &Default::default())
        .unwrap();
    let plans: Vec<_> = build
        .root()
        .design
        .instances
        .iter()
        .map(|call| build.specialization_plan(&call.definition).unwrap())
        .collect();
    assert_eq!(plans.len(), 64);
    assert!(!ptr::eq(plans[0], plans[1]));
    let mut lanes: Vec<_> = plans
        .iter()
        .enumerate()
        .map(|(i, plan)| {
            assert!(ptr::eq(*plan, plans[i % 2]));
            plan.interpreter().unwrap()
        })
        .collect();
    let mut bank = build.simulation_plan().unwrap().interpreter().unwrap();
    // Drive all lanes for 65 edges, then disable one more lane per edge.
    for t in 0..=128u32 {
        let rst = u32::from(t == 0);
        let enable = u64::MAX << t.saturating_sub(65);
        let input = Values::from([("r".into(), rst.into()), ("en".into(), enable.into())]);
        let actual = bank.step(&input).unwrap();
        for (i, lane) in lanes.iter_mut().enumerate() {
            let run = ((enable >> i) & 1) as u32;
            let sample = lane.step(&pins([("rst", rst), ("run", run)])).unwrap();
            let output = format!("q{i}");
            let expected = t.min(65 + i as u32) % (1 << (6 + i % 2));
            assert_eq!(actual.after[&output], expected.into());
            assert_eq!(sample.after["data"], actual.after[&output]);
            assert_eq!(
                sample.before.as_ref().map(|s| &s["data"]),
                actual.before.as_ref().map(|s| &s[&output])
            );
        }
    }
}

#[test]
fn simulation_borrows_only_flat_graphs_and_owned_copies_stay_independent() {
    let mut project = Project::default();
    let build = project
        .build(&sources(), "top", &Default::default())
        .unwrap();
    let child = &build.root().design.instances[3].definition;
    let original = &build.definitions[child].design;
    let child_plan = build.specialization_plan(child).unwrap();
    assert!(ptr::eq(child_plan.design(), original));
    let flat = build.simulation_plan().unwrap();
    assert!(!ptr::eq(flat.design(), &build.root().design));
    assert!(flat.design().instances.is_empty());

    let files = BTreeMap::from([("counter".to_owned(), COUNTER.to_owned())]);
    let top = project
        .build(&files, "counter", &Default::default())
        .unwrap();
    let plan = top.simulation_plan().unwrap();
    assert!(ptr::eq(plan.design(), &top.root().design));
    let mut copy = top.simulation_design().unwrap();
    copy.nodes.clear();
    assert!(!plan.design().nodes.is_empty());
}
