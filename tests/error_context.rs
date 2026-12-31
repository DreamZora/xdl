//! Keep the original location when adding nested instance and timing context.
use std::collections::BTreeMap;
use xumi::{project::Project, Error};

const TOP: &str = "project:1/Pair.xum";
const LANE: &str = "project:1/Lane.xum";
const LEAF: &str = "project:1/counter.xum";
const PAIR: &str = include_str!("../examples/hierarchy/Pair.xum");
const COUNTER: &str = include_str!("../examples/counter/next.xum");

fn files() -> BTreeMap<String, String> {
    BTreeMap::from([
        (TOP.into(), PAIR.into()),
        (
            LANE.into(),
            include_str!("../examples/hierarchy/Lane.xum").into(),
        ),
        (LEAF.into(), COUNTER.into()),
    ])
}

fn check(error: &Error, primary: &str, line: usize, secondary: &str, other: usize) {
    assert_eq!(error.source.as_deref(), Some(primary));
    assert_eq!(error.at.line, line);
    let ctx = error.context.as_ref().unwrap();
    let (file, at) = ctx.secondary.as_ref().unwrap();
    assert_eq!(file, secondary);
    assert_eq!(at.line, other);
    assert!(at.column > 0 && at.end_column >= at.column);
    assert!(ctx.event.is_none());
}

fn instance(error: &Error, path: &str, width: u32) {
    let ctx = error.context.as_ref().unwrap();
    assert_eq!(ctx.instance.as_deref(), Some(path));
    assert_eq!(ctx.parameters.as_ref().unwrap()["W"], width.into());
}

#[test]
fn child_errors_retain_actual_arguments_and_innermost_call() {
    let mut project = Project::default();
    let mut sources = files();
    let params = BTreeMap::from([("W".into(), 33u32.into())]);
    let bad = project.build(&sources, TOP, &params).unwrap_err();
    assert_eq!(bad.code, "E_CONSTRAINT");
    check(&bad, LANE, 3, TOP, 8);
    instance(&bad, "Pair.wide", 66);

    project.build(&sources, TOP, &Default::default()).unwrap();
    sources.insert(LEAF.into(), COUNTER.replace("count +% 1", "missing"));
    for p in [&mut project, &mut Project::default()] {
        let e = p.build(&sources, TOP, &Default::default()).unwrap_err();
        assert_eq!(e.code, "E_NAME");
        check(&e, LEAF, 7, LANE, 5);
        instance(&e, "Pair.narrow.counter", 8);
    }
    sources.remove(LEAF);
    let missing = project
        .build(&sources, TOP, &Default::default())
        .unwrap_err();
    assert_eq!(missing.code, "E_MODULE");
    instance(&missing, "Pair.narrow.counter", 8);
}

#[test]
fn default_parameters_and_related_port_survive_parent_context() {
    let mut sources = files();
    sources.insert(
        LANE.into(),
        sources[LANE]
            .replace("Counter[W = W]", "Counter")
            .replace("enable = run", "enable = 2"),
    );
    let bad = Project::default()
        .build(&sources, TOP, &Default::default())
        .unwrap_err();
    check(&bad, LANE, 5, LEAF, 2);
    instance(&bad, "Pair.narrow.counter", 4);
}

#[test]
fn duplicate_declarations_refer_to_the_first_source_span() {
    let mut sources = files();
    sources.insert("z.xum".into(), format!("// moved\n{COUNTER}"));
    let bad = Project::default()
        .build(&sources, TOP, &Default::default())
        .unwrap_err();
    assert_eq!(bad.code, "E_MODULE");
    check(&bad, "z.xum", 2, LEAF, 1);
    sources.remove("z.xum");
    sources.insert(LEAF.into(), COUNTER.replace("reg count", "reg enable"));
    let bad = Project::default()
        .build(&sources, TOP, &Default::default())
        .unwrap_err();
    assert_eq!(bad.code, "E_DUP");
    check(&bad, LEAF, 5, LEAF, 2);
    instance(&bad, "Pair.narrow.counter", 8);
}

#[test]
fn timing_conflicts_keep_both_constraints_and_the_bound_instance() {
    let sources = files();
    let board = ("clock.xumt", "timing for Pair {\n clock clk = 20ns\n}");
    let mut project = Project::default();
    let args = Default::default();
    let baseline = project
        .build_with_timing(&sources, TOP, &args, &[board])
        .unwrap();
    for (path, width) in [("Pair", 8), ("Pair.wide.counter", 16)] {
        let local = format!("timing for {path} {{ clock clk = 10ns }}");
        for p in [&mut project, &mut Project::default()] {
            let error = p
                .build_with_timing(&sources, TOP, &args, &[("other.xumt", &local), board])
                .unwrap_err();
            assert_eq!(error.code, "E_TIMING_CONFLICT");
            check(&error, "other.xumt", 1, board.0, 2);
            instance(&error, path, width);
        }
    }
    let restored = project
        .build_with_timing(&sources, TOP, &args, &[board])
        .unwrap();
    assert_eq!(baseline.timing_json(), restored.timing_json());
    assert!(restored.rebuilt.is_empty());
    assert!(!restored.timing_rebound);
}

#[test]
fn timing_ports_and_requirements_point_to_the_conflicting_origin() {
    let board = ("board.xumt", "timing for Counter {\n clock clk = 20ns\n output value relative rising(clk) min 0ns max 5ns\n}");
    for (requirement, line) in [
        ("require hz(100000000) == frequency(clk)", 2),
        ("output value relative rising(clk) min 0ns max 6ns", 3),
    ] {
        let other = format!("timing for Counter {{ {requirement} }}");
        let error = xumi::compile_with_timing(
            LEAF,
            COUNTER,
            &Default::default(),
            &[("z.xumt", &other), board],
        )
        .unwrap_err();
        assert_eq!(error.code, "E_TIMING_CONFLICT");
        check(&error, "z.xumt", 1, board.0, line);
        instance(&error, "Counter", 4);
    }
}

#[test]
fn child_argument_failure_does_not_report_parent_overrides_as_child_values() {
    let mut sources = files();
    sources.insert(
        TOP.into(),
        PAIR.replace("Lane[W = W]", "Lane[W = 5, W = W]"),
    );
    let error = Project::default()
        .build(&sources, TOP, &Default::default())
        .unwrap_err();
    assert_eq!(error.code, "E_DUP");
    instance(&error, "Pair.narrow", 5);
    check(&error, TOP, 7, TOP, 7);
    let (_, previous) = error.context.unwrap().secondary.unwrap();
    assert!(error.at.column > previous.column);
}

#[test]
fn combinational_loop_keeps_the_inner_port_and_outer_binding() {
    let sources = BTreeMap::from([
        (
            TOP.into(),
            "module Loop(out q:bit){\n inst u=Pass(x=u.y)\n drive q=u.y }".into(),
        ),
        (
            LEAF.into(),
            "module Pass(in x:bit,out y:bit){drive y=x}".into(),
        ),
    ]);
    let error = Project::default()
        .build(&sources, TOP, &Default::default())
        .unwrap_err();
    assert_eq!(error.code, "E_COMB_LOOP");
    check(&error, TOP, 2, LEAF, 1);
}
