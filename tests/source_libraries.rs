//! In-memory library graphs must obey the same scoping and cache rules as the CLI.
use std::{collections::BTreeMap, fs, process::Command};
use xumi::project::{load_imports, load_imports_at, source_manifest, Build, Project};

type Files = BTreeMap<String, String>;
const TOP: &str = r#"// library Client
import A from "库/a.xum"
import B from "库/b.xum"
module Client(in d:bit, out q:bit) {
    inst first = A.Cell(d=d)
    inst second = B.Cell(d=first.q)
    drive q = second.q
}"#;

fn graph() -> Files {
    [
        ("Top.xum", TOP),
        (
            "库/a.xum",
            r#"library A { export Cell from "a/Cell.xum" private Invert from "a/In vert.xum" }"#,
        ),
        ("库/b.xum", r#"library B { export Cell from "b/Cell.xum" }"#),
        (
            "库/a/Cell.xum",
            "module Cell(in d:bit,out q:bit) { inst n = Invert(d=d) drive q=n.q }",
        ),
        (
            "库/a/In vert.xum",
            "module Invert(in d:bit,out q:bit) { drive q = !d }",
        ),
        (
            "库/b/Cell.xum",
            "module Cell(in d:bit,out q:bit) { drive q = d }",
        ),
    ]
    .into_iter()
    .map(|(p, t)| (p.to_owned(), t.to_owned()))
    .collect()
}

fn build(project: &mut Project, files: &Files) -> xumi::Result<Build> {
    project.build(files, "Top.xum", &BTreeMap::new())
}

#[test]
fn same_named_definitions_are_independent_and_private_is_lexical() {
    let mut files = graph();
    let mut project = Project::default();
    let initial = build(&mut project, &files).unwrap();
    assert_eq!(initial.order, ["A$$Invert", "A$$Cell", "B$$Cell", "Client"]);
    let map = initial.netmap(true).unwrap();
    assert_eq!(map["sources"].as_object().unwrap().len(), 6);
    let info = source_manifest(&files).unwrap();
    for row in info["files"].as_array().unwrap() {
        assert_eq!(row["sha256"], map["sources"][row["path"].as_str().unwrap()]);
    }
    let leaf = files.get_mut("库/a/In vert.xum").unwrap();
    *leaf = leaf.replace("!d", "d");
    let edited = build(&mut project, &files).unwrap();
    assert_eq!(edited.reused, ["B$$Cell"]);
    assert_eq!(edited.rebuilt, ["A$$Invert", "A$$Cell", "Client"]);
    assert_eq!(
        edited.netmap(true).unwrap(),
        build(&mut Project::default(), &files)
            .unwrap()
            .netmap(true)
            .unwrap()
    );
    let hidden =
        r#"library A { private Cell from "a/Cell.xum" export Invert from "a/In vert.xum" }"#;
    let old = files.insert("库/a.xum".into(), hidden.to_owned()).unwrap();
    let err = build(&mut project, &files).unwrap_err();
    assert_eq!(
        (err.code, err.source.as_deref(), err.at.line),
        ("E_VISIBILITY", Some("Top.xum"), 5)
    );
    files.insert("库/a.xum".into(), old);
    let restored = build(&mut project, &files).unwrap();
    assert!(restored.rebuilt.is_empty());
    assert_eq!(restored.dump(), edited.dump());
    files.insert("Top.xum".into(), TOP.replace("A.Cell", "A.Invert"));
    assert_eq!(
        build(&mut project, &files).unwrap_err().code,
        "E_VISIBILITY"
    );
    files.insert("Top.xum".into(), TOP.replace("A.Cell", "Invert"));
    let missing = build(&mut project, &files).unwrap_err();
    assert_eq!(missing.code, "E_MODULE");
    assert!(missing.message.contains("--lib"));
}

#[test]
fn module_cannot_borrow_an_import_or_fall_back_to_a_global() {
    let mut files = graph();
    files.insert(
        "Invert.xum".into(),
        "module Invert(in d:bit,out q:bit) { drive q=d }".into(),
    );
    let from = files["库/a/Cell.xum"].clone();
    for (target, code) in [("B.Cell", "E_IMPORT"), ("Other", "E_MODULE")] {
        files.insert("库/a/Cell.xum".into(), from.replace("Invert", target));
        files.insert(
            "Other.xum".into(),
            "module Other(in d:bit,out q:bit) { drive q=d }".into(),
        );
        let error = build(&mut Project::default(), &files).unwrap_err();
        assert_eq!(
            (error.code, error.source.as_deref()),
            (code, Some("库/a/Cell.xum"))
        );
        if target == "Other" {
            assert_eq!((error.at.line, error.at.column), (1, 44));
            assert!(error.message.contains("A$$Other at Client.first.n"));
            assert!(error.message.contains("library A"));
            assert!(!error.message.contains("--lib"));
        }
    }
}

#[test]
fn diamond_reads_once_and_a_cycle_has_a_call_site() {
    let mut files = graph();
    files.insert(
        "库/b/Cell.xum".into(),
        format!("import A from \".././a.xum\"\n{}", files["库/b/Cell.xum"]),
    );
    let mut src = BTreeMap::from([("Top.xum".into(), TOP.to_owned())]);
    let mut reads = vec![];
    load_imports(&mut src, |file| {
        reads.push(file.to_owned());
        files.get(file).cloned().ok_or("unexpected input")
    })
    .unwrap();
    assert_eq!(src, files);
    assert_eq!(reads.len(), files.len() - 1);
    build(&mut Project::default(), &src).unwrap();
    src.insert(
        "库/a/Cell.xum".into(),
        format!("import B from \"../b.xum\"\n{}", src["库/a/Cell.xum"]),
    );
    let err = source_manifest(&src).unwrap_err();
    assert_eq!((err.code, err.at.line), ("E_CYCLE", 1));
    assert!(err.message.contains("B") && err.message.contains("A"));
}

#[test]
fn invalid_index_edges_have_precise_diagnostics() {
    let files = graph();
    for (path, wrong, code) in [
        (
            "库/a.xum",
            r#"library A { export Wrong from "a/Cell.xum" }"#,
            "E_LIBRARY",
        ),
        (
            "库/a.xum",
            r#"library A { export Cell from "absent.xum" }"#,
            "E_LIBRARY",
        ),
        (
            "库/a.xum",
            r#"library Z { export Cell from "a/Cell.xum" }"#,
            "E_IMPORT",
        ),
        (
            "库/b.xum",
            r#"library A { export Cell from "b/Cell.xum" }"#,
            "E_LIBRARY",
        ),
        (
            "库/b.xum",
            r#"library B { export Cell from "a/Cell.xum" }"#,
            "E_LIBRARY",
        ),
    ] {
        let mut bad = files.clone();
        bad.insert(path.into(), wrong.into());
        let error = source_manifest(&bad).unwrap_err();
        assert_eq!(error.code, code);
        assert!(error.source.is_some());
    }
    let mut src = BTreeMap::from([("Top.xum".into(), TOP.to_owned())]);
    let err = load_imports_at(&mut src, |path, parent, at| {
        Err((path.to_owned(), parent.to_owned(), at.line))
    })
    .unwrap_err();
    assert_eq!(err, ("库/a.xum".into(), "Top.xum".into(), 2));
}

#[test]
fn output_must_not_overwrite_transitive_dependencies() {
    let dir = std::env::temp_dir().join(format!("xumi-library-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let files = graph();
    for (name, body) in &files {
        let path = dir.join(name);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, body).unwrap();
    }
    fs::hard_link(dir.join("库/a/In vert.xum"), dir.join("alias")).unwrap();
    for (kind, path) in [
        ("sv", "库/b.xum"),
        ("sources", "alias"),
        ("rtlil", "库/a/In vert.xum"),
    ] {
        let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&dir)
            .env_clear()
            .args(["Top.xum", "--emit", kind, "-o", path])
            .output()
            .unwrap();
        assert!(!out.status.success());
        assert!(String::from_utf8_lossy(&out.stderr).contains("overwrite input"));
    }
    for (name, body) in &files {
        assert_eq!(fs::read_to_string(dir.join(name)).unwrap(), *body);
    }
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_second_spelling_cannot_publish_a_private_member() {
    let mut files = graph();
    for alias in ["./库/a/In vert.xum", "库/x/../a/In vert.xum"] {
        files.insert(alias.into(), files["库/a/In vert.xum"].clone());
        assert_eq!(source_manifest(&files).unwrap_err().code, "E_LIBRARY");
        assert_eq!(
            build(&mut Project::default(), &files).unwrap_err().code,
            "E_LIBRARY"
        );
        files.remove(alias);
    }
    let mut project = Project::default();
    let err = project
        .build(&files, "库/a/In vert.xum", &BTreeMap::new())
        .unwrap_err();
    assert_eq!(err.code, "E_VISIBILITY");
    let public = project
        .build(&files, "库/a/Cell.xum", &BTreeMap::new())
        .unwrap();
    assert_eq!(public.order, ["A$$Invert", "A$$Cell"]);
}
