//! A logical library's identity comes from the graph, never its local alias.
use std::collections::BTreeMap;
use xdl::project::{load_mapped_imports_at, source_manifest_with_libraries, Build, Project};

type Files = BTreeMap<String, String>;
const TOP: &str = r#"import left.math as A
import right.math as B
module Top(in d: bit, out q: bit) {
    inst u = A.Cell(d=d)
    inst v = B.Cell(d=u.q)
    drive q = v.q
}"#;
const LIB: &str = r#"library Math { export Cell from "Cell.xdl" private Raw from "Raw.xdl" }"#;

fn fixture() -> (Files, Files) {
    let mut files = Files::from([("app/Top.xdl".into(), TOP.to_string())]);
    let mut roots = Files::new();
    for (key, dir, expr) in [("left.math", "l", "!d"), ("right.math", "r", "d")] {
        roots.insert(key.into(), format!("lib/{dir}/index.xdl"));
        files.insert(format!("lib/{dir}/index.xdl"), LIB.to_string());
        files.insert(
            format!("lib/{dir}/Cell.xdl"),
            "module Cell(in d:bit,out q:bit) { inst x = Raw(d=d) drive q=x.q }".into(),
        );
        files.insert(
            format!("lib/{dir}/Raw.xdl"),
            format!("module Raw(in d:bit,out q:bit) {{ drive q={expr} }}"),
        );
    }
    (files, roots)
}

fn build(project: &mut Project, files: &Files, roots: &Files) -> xdl::Result<Build> {
    project.build_with_libraries(
        files,
        "app/Top.xdl",
        &Default::default(),
        &[],
        &Files::new(),
        roots,
    )
}

#[test]
fn two_math_libraries_get_distinct_private_identities() {
    let (mut files, mut roots) = fixture();
    roots.insert("unused.math".into(), "not/on/disk.xdl".into());
    let mut snapshot = Files::from([("app/Top.xdl".into(), TOP.into())]);
    let mut reads = 0;
    load_mapped_imports_at(&mut snapshot, &roots, |path, _, _| {
        reads += 1;
        files.get(path).cloned().ok_or("unexpected read")
    })
    .unwrap();
    assert_eq!(reads, 6);
    assert_eq!(snapshot, files);
    let mut session = Project::default();
    let first = build(&mut session, &snapshot, &roots).unwrap();
    assert_eq!(
        first.order,
        [
            "left$math$$Raw",
            "left$math$$Cell",
            "right$math$$Raw",
            "right$math$$Cell",
            "Top"
        ]
    );
    let report = source_manifest_with_libraries(&snapshot, &roots).unwrap();
    assert_eq!(report["bindings"][0]["local"], "A");
    assert_eq!(report["bindings"][1]["key"], "right.math");
    for row in report["files"].as_array().unwrap() {
        let path = row["path"].as_str().unwrap();
        if path.starts_with("lib/") {
            assert_eq!(row["library"], "Math");
            assert_eq!(
                row["key"],
                if path.starts_with("lib/l/") {
                    "left.math"
                } else {
                    "right.math"
                }
            );
            assert_eq!(row["public"], !path.ends_with("/Raw.xdl"));
        }
    }
    files.insert(
        "app/Top.xdl".into(),
        TOP.replace("as A", "as C").replace("A.Cell", "C.Cell"),
    );
    let renamed = build(&mut session, &files, &roots).unwrap();
    assert_eq!(renamed.order, first.order);
    assert_eq!(renamed.rebuilt, ["Top"]);
    files.insert("app/Top.xdl".into(), TOP.replace("B.Cell", "B.Raw"));
    assert_eq!(
        build(&mut session, &files, &roots).unwrap_err().code,
        "E_VISIBILITY"
    );
}

#[test]
fn rebinding_swaps_sources_even_for_identical_headers() {
    let (files, mut roots) = fixture();
    let mut session = Project::default();
    let old = build(&mut session, &files, &roots).unwrap();
    let old_key = roots
        .insert("left.math".into(), roots["right.math"].clone())
        .unwrap();
    assert_eq!(
        build(&mut session, &files, &roots).unwrap_err().code,
        "E_LIBRARY"
    );
    roots.insert("right.math".into(), old_key);
    let edited = build(&mut session, &files, &roots).unwrap();
    assert_ne!(edited.dump(), old.dump());
    assert_eq!(
        edited.dump(),
        build(&mut Project::default(), &files, &roots)
            .unwrap()
            .dump()
    );
    assert_eq!(edited.rebuilt.len(), 5);
    assert_eq!(edited.order, old.order);
    assert!(build(&mut session, &files, &roots)
        .unwrap()
        .rebuilt
        .is_empty());
}

#[test]
fn aliases_cannot_hide_cycles_or_implicitly_load_a_missing_key() {
    let (mut files, mut roots) = fixture();
    for (dir, other) in [("l", "right.math"), ("r", "left.math")] {
        let key = format!("lib/{dir}/Cell.xdl");
        let text = format!("import {other} as Peer\n{}", files[&key]);
        files.insert(key, text);
    }
    let err = source_manifest_with_libraries(&files, &roots).unwrap_err();
    assert_eq!(err.code, "E_CYCLE");
    assert!(err.message.contains("left.math") && err.message.contains("right.math"));
    roots.remove("right.math");
    assert_eq!(
        build(&mut Project::default(), &files, &roots)
            .unwrap_err()
            .code,
        "E_IMPORT"
    );
}

#[test]
fn an_unused_binding_cannot_trigger_extra_io_or_change_an_error() {
    let sources = Files::from([
        (
            "Top.xdl".into(),
            r#"import Wrong from "x.xdl"
import Other from "y.xdl"
module Top(in d:bit,out q:bit) { drive q=d }"#
                .into(),
        ),
        (
            "x.xdl".into(),
            r#"library Bad { export Cell from "absent.xdl" }"#.into(),
        ),
        (
            "y.xdl".into(),
            r#"library Bad { export Cell from "ok.xdl" }"#.into(),
        ),
        (
            "ok.xdl".into(),
            "module Cell(in d:bit,out q:bit) { drive q=d }".into(),
        ),
    ]);
    let read = |roots: &Files| {
        let mut seen = vec![];
        let mut files = Files::from([("Top.xdl".into(), sources["Top.xdl"].clone())]);
        let _ = load_mapped_imports_at(&mut files, roots, |p, _, _| {
            seen.push(p.to_owned());
            sources.get(p).cloned().ok_or(())
        });
        seen
    };
    let unused = Files::from([("extras".into(), "x.xdl".into())]);
    assert_eq!(read(&unused), read(&Files::new()));
}
