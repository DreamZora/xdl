//! Keep the original location when adding nested instance and timing context.
use std::collections::BTreeMap;
use xdl::{project::Project, Error};

const TOP: &str = "project:1/Pair.xdl";
const LANE: &str = "project:1/Lane.xdl";
const LEAF: &str = "project:1/counter.xdl";
const PAIR: &str = include_str!("../examples/hierarchy/Pair.xdl");
const COUNTER: &str = include_str!("../examples/counter/next.xdl");

fn files() -> BTreeMap<String, String> {
    BTreeMap::from([
        (TOP.into(), PAIR.into()),
        (
            LANE.into(),
            include_str!("../examples/hierarchy/Lane.xdl").into(),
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
    sources.insert("z.xdl".into(), format!("// moved\n{COUNTER}"));
    let bad = Project::default()
        .build(&sources, TOP, &Default::default())
        .unwrap_err();
    assert_eq!(bad.code, "E_MODULE");
    check(&bad, "z.xdl", 2, LEAF, 1);
    sources.remove("z.xdl");
    sources.insert(LEAF.into(), COUNTER.replace("reg count", "reg enable"));
    let bad = Project::default()
        .build(&sources, TOP, &Default::default())
        .unwrap_err();
    assert_eq!(bad.code, "E_DUP");
    check(&bad, LEAF, 5, LEAF, 2);
    instance(&bad, "Pair.narrow.counter", 8);
}
