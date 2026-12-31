//! A common external reset reaches distinct state slots through renamed ports.
use serde_json::json;
use std::collections::BTreeMap;
use xumi::{project::Project, sim::Values};

const TOP: &str = include_str!("../examples/async_hierarchy/Pipeline.xum");
const STAGE: &str = include_str!("../examples/async_hierarchy/Stage.xum");

fn sources(top: &str, stage: &str) -> BTreeMap<String, String> {
    BTreeMap::from([
        ("parent".into(), top.into()),
        ("child".into(), stage.into()),
    ])
}

#[test]
fn renamed_pins_reach_both_children_in_timing_and_all_four_maps() {
    let build = Project::default()
        .build_with_timing(
            &sources(TOP, STAGE),
            "parent",
            &Default::default(),
            &[("board", "timing for Pipeline { clock clk = 10ns }")],
        )
        .unwrap();
    assert_eq!(build.definitions.len(), 2);
    let map = build.netmap(true).unwrap();
    let timing = &map["timing"];
    assert_eq!(timing["sta"], "not_run");
    assert!(timing["unconstrained_io"]
        .as_array()
        .unwrap()
        .contains(&json!("rst_n")));
    let bindings = timing["clock_bindings"].as_array().unwrap();
    assert_eq!(bindings.len(), 2);
    for name in ["a", "b"] {
        let path = format!("Pipeline.{name}");
        let clock = bindings.iter().find(|c| c["instance"] == path).unwrap();
        assert_eq!(clock["root_port"], "clk");
        assert_eq!(clock["port"], "c");
        let pins = &map["definitions"]["Pipeline"]["instances"][name]["pins"];
        for (formal, actual) in [("c", "clk"), ("clear_n", "rst_n")] {
            assert_eq!(pins[formal]["references"], json!([actual]));
            for target in ["sv", "v", "rtlil", "gates"] {
                assert_eq!(pins[formal][target]["name"], formal);
            }
        }
    }
}

#[test]
fn failed_child_edit_preserves_only_the_last_good_plan_and_never_its_history() {
    let mut project = Project::default();
    let compile = |project: &mut Project, stage: &str| {
        project.build(&sources(TOP, stage), "parent", &Default::default())
    };
    let original = compile(&mut project, STAGE).unwrap();
    let initial = original.simulation_plan().unwrap();
    assert!(matches!(initial.interpreter(), Err(e) if e.code == "E_TARGET"));
    #[cfg(feature = "llvm-orc")]
    assert!(matches!(initial.orc(), Err(e) if e.code == "E_TARGET"));
    let row = |clk: u32, rst: u32| {
        Values::from([
            ("clk".into(), clk.into()),
            ("rst_n".into(), rst.into()),
            ("run".into(), 1u32.into()),
            ("data_in".into(), 2u32.into()),
        ])
    };
    let mut old = initial.event_interpreter().unwrap();
    old.event(&row(0, 0)).unwrap();
    assert_eq!(old.event(&row(1, 1)).unwrap()["first"], Some(2u32.into()));

    for (before, after, code, actual, detail) in [
        (
            "async low",
            "async high",
            "E_RESET",
            "rst_n",
            "async high(clear_n)",
        ),
        (
            "async low",
            "sync low",
            "E_RESET",
            "rst_n",
            "sync low(clear_n)",
        ),
        ("rising", "falling", "E_CLOCK", "clk", "Falling"),
    ] {
        let error = compile(&mut project, &STAGE.replace(before, after)).unwrap_err();
        assert_eq!(error.code, code);
        assert!(error.message.contains(detail), "{error:?}");
        assert_eq!(error.source.as_deref(), Some("parent"));
        let line = TOP.lines().nth(error.at.line - 1).unwrap();
        assert_eq!(&line[error.at.column - 1..error.at.end_column - 1], actual);
        let context = error.context.unwrap();
        assert_eq!(context.instance.as_deref(), Some("Pipeline.a"));
        let (file, at) = context.secondary.unwrap();
        assert_eq!(file, "child");
        assert!(STAGE
            .lines()
            .nth(at.line - 1)
            .unwrap()
            .contains("domain unit"));
    }

    let restored = compile(&mut project, STAGE).unwrap();
    assert!(restored.rebuilt.is_empty());
    let hit = restored.simulation_plan().unwrap();
    assert!(std::ptr::eq(initial, hit));
    let mut fresh = hit.event_interpreter().unwrap();
    assert!(fresh
        .event(&row(1, 1))
        .unwrap()
        .values()
        .all(Option::is_none));
    let changed = compile(&mut project, &STAGE.replace(" = 0", " = 1")).unwrap();
    assert_eq!(changed.rebuilt.len(), 2);
    let mut new = changed
        .simulation_plan()
        .unwrap()
        .event_interpreter()
        .unwrap();
    let reset = new.event(&row(0, 0)).unwrap();
    assert_eq!(reset["first"], Some(1u32.into()));
    assert_eq!(reset["second"], Some(1u32.into()));
    assert_eq!(reset["data_out"], Some(3u32.into()));
    assert_eq!(old.event(&row(1, 1)).unwrap()["first"], Some(2u32.into()));
}

#[test]
fn reset_domains_cannot_be_mixed_or_synthesized_from_data() {
    for (top, child, code) in [
        (
            TOP.replace("async low", "sync low"),
            STAGE.into(),
            "E_RESET",
        ),
        (
            TOP.replace("clear_n = rst_n", "clear_n = !rst_n"),
            STAGE.into(),
            "E_RESET",
        ),
        (TOP.replace("c = clk", "c = run"), STAGE.into(), "E_CLOCK"),
        (
            TOP.into(),
            STAGE.replace("async low", "async_sync low"),
            "E_RESET",
        ),
        (
            TOP.into(),
            STAGE
                .replace("bit @unit", "bit @async")
                .replace("enable ? d : held", "d"),
            "E_DOMAIN",
        ),
    ] {
        let error = Project::default()
            .build(&sources(&top, &child), "parent", &Default::default())
            .unwrap_err();
        assert_eq!(error.code, code, "{error:?}");
        assert_eq!(
            error.context.unwrap().instance.as_deref(),
            Some("Pipeline.a")
        );
    }
}
