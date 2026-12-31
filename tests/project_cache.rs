//! Compare every snapshot with an independent, empty project. Check pointer
//! identity too: an unchanged result alone cannot demonstrate actual reuse.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use std::sync::Arc;
use xumi::project::{Build, Project};

type Sources = BTreeMap<String, String>;
const TOP: &str = "top.xum";
const LANE: &str = "lane.xum";
const LEAF: &str = "leaf.xum";

fn sources() -> Sources {
    [
        (TOP, include_str!("../examples/hierarchy/Pair.xum")),
        (LANE, include_str!("../examples/hierarchy/Lane.xum")),
        (LEAF, include_str!("../examples/counter/next.xum")),
    ]
    .into_iter()
    .map(|(path, text)| (path.into(), text.into()))
    .collect()
}

fn check(project: &mut Project, sources: &Sources, top: &str, w: u32) -> Build {
    let params = BTreeMap::from([("W".to_owned(), BigUint::from(w))]);
    let warm = project.build(sources, top, &params).unwrap();
    let cold = Project::default().build(sources, top, &params).unwrap();
    assert_eq!(warm.order, cold.order);
    assert_eq!(warm.signature(), cold.signature());
    assert_eq!(warm.dump(), cold.dump());
    for target in ["sv", "v"] {
        for comments in [true, false] {
            assert_eq!(
                warm.rtl(target, comments, false).unwrap(),
                cold.rtl(target, comments, false).unwrap()
            );
        }
    }
    warm
}

fn failure(project: &mut Project, sources: &Sources, expected: &str) {
    let run = |p: &mut Project| p.build(sources, TOP, &BTreeMap::new()).unwrap_err();
    let err = run(project);
    assert_eq!(err.code, expected, "{err:?}");
    assert_eq!(
        format!("{err:?}"),
        format!("{:?}", run(&mut Project::default()))
    );
}

#[test]
fn moving_a_definition_between_top_and_child_reuses_checks_but_not_its_rtl_symbol() {
    let mut p = Project::default();
    let src = sources();
    let base = check(&mut p, &src, TOP, 8);
    let original = base.rtl("sv", true, false).unwrap();
    let middle = check(&mut p, &src, LANE, 16);
    assert!(middle.rebuilt.is_empty());
    assert!(Arc::ptr_eq(
        &middle.definitions["Lane"],
        &base.definitions["Lane$W$16"]
    ));
    let restored = check(&mut p, &src, TOP, 8);
    assert_eq!(restored.reused, ["Counter$W$16", "Lane$W$16"]);
    assert!(Arc::ptr_eq(
        &restored.definitions["Lane$W$16"],
        &middle.definitions["Lane"]
    ));
    assert_eq!(base.rtl("sv", true, false).unwrap(), original);
    let different = check(&mut p, &src, LANE, 32);
    assert_eq!(different.rebuilt, ["Counter$W$32", "Lane"]);
}

#[test]
fn actual_identity_and_reachable_set_follow_parameter_edits() {
    let mut p = Project::default();
    let mut src = sources();
    let base = check(&mut p, &src, TOP, 8);
    src.insert(
        "unused".into(),
        "module Unused (in i:bit) { not reached".into(),
    );
    let unchanged = p.build(&src, TOP, &BTreeMap::new()).unwrap();
    assert!(unchanged.rebuilt.is_empty());
    for name in &base.order {
        assert!(Arc::ptr_eq(
            &base.definitions[name],
            &unchanged.definitions[name]
        ));
    }
    let wide = check(&mut p, &src, TOP, 16);
    assert_eq!(wide.rebuilt, ["Counter$W$32", "Lane$W$32", "Pair"]);
    assert_eq!(wide.reused, ["Counter$W$16", "Lane$W$16"]);
    assert!(!wide.definitions.contains_key("Lane$W$8"));
    let back = check(&mut p, &src, TOP, 8);
    assert_eq!(back.rebuilt, ["Counter$W$8", "Lane$W$8", "Pair"]);
    assert!(Arc::ptr_eq(
        &wide.definitions["Lane$W$16"],
        &back.definitions["Lane$W$16"]
    ));
}

#[test]
fn deleting_moving_renaming_and_repairing_never_publishes_a_partial_snapshot() {
    let mut p = Project::default();
    let mut src = sources();
    let old = check(&mut p, &src, TOP, 8);
    let leaf = src.remove(LEAF).unwrap();
    failure(&mut p, &src, "E_MODULE");
    let moved = "renamed.xum";
    src.insert(moved.into(), leaf.clone());
    let new = check(&mut p, &src, TOP, 8);
    assert_eq!(new.rebuilt.len(), 5);
    for target in ["sv", "v"] {
        assert_eq!(
            old.rtl(target, true, false).unwrap().replace(LEAF, moved),
            new.rtl(target, true, false).unwrap()
        );
    }
    for (text, code) in [
        (leaf.replace("module Counter", "module Renamed"), "E_MODULE"),
        (leaf.replace("value", "changed"), "E_NAME"),
        (
            leaf.replace("next count", "inst back = Lane[W=W+1]() next count"),
            "E_CYCLE",
        ),
        (
            leaf.replace("drive value = count", "drive value = bad"),
            "E_NAME",
        ),
    ] {
        src.insert(moved.into(), text);
        failure(&mut p, &src, code);
        src.insert(moved.into(), leaf.clone());
        let fixed = check(&mut p, &src, TOP, 8);
        assert!(fixed.rebuilt.is_empty());
        assert!(Arc::ptr_eq(
            &new.definitions["Pair"],
            &fixed.definitions["Pair"]
        ));
    }
}

#[test]
fn top_constraints_do_not_follow_a_design_into_its_parent() {
    let mut p = Project::default();
    let mut src = sources();
    let params = BTreeMap::from([("W".into(), 8u32.into())]);
    let files = [("board.xumt", "timing for Lane { clock clk = 50MHz }")];
    let lane = p.build_with_timing(&src, LANE, &params, &files).unwrap();
    assert_eq!(lane.timing.clocks.len(), 1);
    let pair = check(&mut p, &src, TOP, 8);
    assert!(pair.timing.clocks.is_empty());
    assert!(Arc::ptr_eq(
        &lane.definitions["Lane"],
        &pair.definitions["Lane$W$8"]
    ));
    let rebound = p.build_with_timing(&src, LANE, &params, &files).unwrap();
    assert_eq!(rebound.timing.clocks.len(), 1);
    src.insert(
        LANE.into(),
        src[LANE].replace("clk: clock", "clk: clock @period(20ns)"),
    );
    check(&mut p, &src, LANE, 8);
    failure(&mut p, &src, "E_TIMING_TARGET");
}

#[test]
fn child_body_error_preserves_leaf_and_direct_call_coordinates() {
    let mut src = sources();
    src.insert(
        LEAF.into(),
        src[LEAF].replace("drive value = count", "drive value = wrong"),
    );
    let e = Project::default()
        .build(&src, TOP, &Default::default())
        .unwrap_err();
    assert_eq!(e.source.as_deref(), Some(LEAF));
    assert_eq!(e.at.line, 8);
    assert_eq!(e.code, "E_NAME");
    assert!(e.message.contains("Pair.narrow.counter"));
    assert!(e.message.contains("lane.xum:5:14"), "{e:?}");
}

#[test]
fn single_source_api_and_project_reject_recursion_at_the_same_site() {
    let text = "module A(in x:bit,out y:bit) { inst u=A(x=x) drive y=u.y }";
    let params = Default::default();
    let a = xumi::compile(TOP, text, &params).unwrap_err();
    let b = Project::default()
        .build(&BTreeMap::from([(TOP.into(), text.into())]), TOP, &params)
        .unwrap_err();
    assert_eq!((a.code, a.at), ("E_CYCLE", b.at));
    assert_eq!(b.code, "E_CYCLE");
}
