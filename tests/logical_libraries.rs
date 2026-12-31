//! A logical library's identity comes from the graph, never its local alias.
use std::collections::BTreeMap;
use xumi::project::{load_mapped_imports_at, source_manifest_with_libraries, Build, Project};

type Files = BTreeMap<String, String>;
const TOP: &str = r#"import left.math as A
import right.math as B
module Top(in d: bit, out q: bit) {
    inst u = A.Cell(d=d)
    inst v = B.Cell(d=u.q)
    drive q = v.q
}"#;
const LIB: &str = r#"library Math { export Cell from "Cell.xum" private Raw from "Raw.xum" }"#;

fn fixture() -> (Files, Files) {
    let mut files = Files::from([("app/Top.xum".into(), TOP.to_string())]);
    let mut roots = Files::new();
    for (key, dir, expr) in [("left.math", "l", "!d"), ("right.math", "r", "d")] {
        roots.insert(key.into(), format!("lib/{dir}/index.xum"));
        files.insert(format!("lib/{dir}/index.xum"), LIB.to_string());
        files.insert(
            format!("lib/{dir}/Cell.xum"),
            "module Cell(in d:bit,out q:bit) { inst x = Raw(d=d) drive q=x.q }".into(),
        );
        files.insert(
            format!("lib/{dir}/Raw.xum"),
            format!("module Raw(in d:bit,out q:bit) {{ drive q={expr} }}"),
        );
    }
    (files, roots)
}

fn build(project: &mut Project, files: &Files, roots: &Files) -> xumi::Result<Build> {
    project.build_with_libraries(
        files,
        "app/Top.xum",
        &Default::default(),
        &[],
        &Files::new(),
        roots,
    )
}

#[test]
fn two_math_libraries_get_distinct_private_identities() {
    let (mut files, mut roots) = fixture();
    roots.insert("unused.math".into(), "not/on/disk.xum".into());
    let mut snapshot = Files::from([("app/Top.xum".into(), TOP.into())]);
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
            assert_eq!(row["public"], !path.ends_with("/Raw.xum"));
        }
    }
    files.insert(
        "app/Top.xum".into(),
        TOP.replace("as A", "as C").replace("A.Cell", "C.Cell"),
    );
    let renamed = build(&mut session, &files, &roots).unwrap();
    assert_eq!(renamed.order, first.order);
    assert_eq!(renamed.rebuilt, ["Top"]);
    files.insert("app/Top.xum".into(), TOP.replace("B.Cell", "B.Raw"));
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
        let key = format!("lib/{dir}/Cell.xum");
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
            "Top.xum".into(),
            r#"import Wrong from "x.xum"
import Other from "y.xum"
module Top(in d:bit,out q:bit) { drive q=d }"#
                .into(),
        ),
        (
            "x.xum".into(),
            r#"library Bad { export Cell from "absent.xum" }"#.into(),
        ),
        (
            "y.xum".into(),
            r#"library Bad { export Cell from "ok.xum" }"#.into(),
        ),
        (
            "ok.xum".into(),
            "module Cell(in d:bit,out q:bit) { drive q=d }".into(),
        ),
    ]);
    let read = |roots: &Files| {
        let mut seen = vec![];
        let mut files = Files::from([("Top.xum".into(), sources["Top.xum"].clone())]);
        let _ = load_mapped_imports_at(&mut files, roots, |p, _, _| {
            seen.push(p.to_owned());
            sources.get(p).cloned().ok_or(())
        });
        seen
    };
    let unused = Files::from([("extras".into(), "x.xum".into())]);
    assert_eq!(read(&unused), read(&Files::new()));
}

#[test]
fn a_late_logical_binding_disambiguates_legacy_names_in_any_order() {
    let mut disk = Files::new();
    for name in ["Left", "Right", "Extra"] {
        disk.insert(
            format!("{name}.xum"),
            format!("library {name} {{ export Mod from \"{name}Mod.xum\" }}"),
        );
        let import = if name == "Extra" {
            "import common.src as Math".to_string()
        } else {
            disk.insert(
                format!("{name}Math.xum"),
                format!("library Math {{ export Cell from \"{name}Cell.xum\" }}"),
            );
            disk.insert(
                format!("{name}Cell.xum"),
                "module Cell(in d:bit,out q:bit) { drive q=d }".into(),
            );
            format!("import Math from \"{name}Math.xum\"")
        };
        disk.insert(
            format!("{name}Mod.xum"),
            format!(
                "{import}\nmodule Mod(in d:bit,out q:bit) {{ inst m=Math.Cell(d=d) drive q=m.q }}"
            ),
        );
    }
    let roots = Files::from([("common.src".into(), "app/LeftMath.xum".into())]);
    for order in [
        [0, 1, 2],
        [0, 2, 1],
        [1, 0, 2],
        [1, 2, 0],
        [2, 0, 1],
        [2, 1, 0],
    ] {
        let mut top = String::new();
        for i in order {
            let name = ["Left", "Right", "Extra"][i];
            top.push_str(&format!("import {name} from \"{name}.xum\"\n"));
        }
        top.push_str("module Top(in d:bit,out q:bit) { inst l=Left.Mod(d=d) inst r=Right.Mod(d=d) inst a=Extra.Mod(d=d) drive q=l.q & r.q & a.q }");
        let mut files = Files::from([("app/Top.xum".into(), top)]);
        let mut reads = 0;
        load_mapped_imports_at(&mut files, &roots, |file, _, _| {
            reads += 1;
            disk.get(file.strip_prefix("app/").unwrap())
                .cloned()
                .ok_or(())
        })
        .unwrap();
        assert_eq!(reads, disk.len(), "order {order:?}");
        source_manifest_with_libraries(&files, &roots).unwrap();
        build(&mut Project::default(), &files, &roots).unwrap();
    }
}
