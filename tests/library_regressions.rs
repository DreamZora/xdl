//! A path-imported library can itself carry the key that distinguishes its peer.
use std::{collections::BTreeMap, fs, sync::Arc};
use xdl::project::{load_mapped_imports_at, source_manifest_with_libraries, Build, Project};

type Texts = BTreeMap<String, String>;

fn files() -> Texts {
    [
        "Top", "host", "Wrap", "first", "second", "BaseCell", "WrapCell",
    ]
    .map(|stem| {
        let path = format!("{stem}.xdl");
        let text = fs::read_to_string(format!("experiments/stage44c/fixture/{path}")).unwrap();
        (path, text)
    })
    .into()
}

fn load(disk: &Texts, keys: &Texts) -> Texts {
    let mut inputs = Texts::from([("Top.xdl".into(), disk["Top.xdl"].clone())]);
    let mut reads = Vec::new();
    load_mapped_imports_at(&mut inputs, keys, |file, _, _| {
        reads.push(file.to_owned());
        disk.get(file).cloned().ok_or(file.to_owned())
    })
    .unwrap();
    assert_eq!(reads.len(), inputs.len() - 1);
    inputs
}

fn build(p: &mut Project, files: &Texts, keys: &Texts) -> xdl::Result<Build> {
    p.build_with_libraries(
        files,
        "Top.xdl",
        &Default::default(),
        &[],
        &Texts::new(),
        keys,
    )
}

fn compare(p: &mut Project, disk: &Texts, keys: &Texts) -> Build {
    let inputs = load(disk, keys);
    assert_eq!(
        inputs.keys().collect::<Vec<_>>(),
        disk.keys().collect::<Vec<_>>()
    );
    let graph = source_manifest_with_libraries(&inputs, keys).unwrap();
    assert_eq!(graph["bindings"].as_array().unwrap().len(), 1);
    assert_eq!(graph["bindings"][0]["source"], "WrapCell.xdl");
    assert_eq!(graph["bindings"][0]["key"], "common.src");
    let hot = build(p, &inputs, keys).unwrap();
    let cold = build(&mut Project::default(), disk, keys).unwrap();
    assert_eq!(
        hot.order,
        ["common$src$$Cell", "Math$$Cell", "Host$$Wrap", "Top"]
    );
    assert_eq!(hot.order, cold.order);
    assert_eq!(hot.dump(), cold.dump());
    assert_eq!(hot.signature(), cold.signature());
    for target in ["v", "sv"] {
        assert_eq!(
            hot.rtl(target, true, false).unwrap(),
            cold.rtl(target, true, false).unwrap()
        );
    }
    hot
}

#[test]
fn an_import_inside_the_second_math_library_resolves_the_first() {
    let mut files = files();
    let keys = Texts::from([
        ("common.src".into(), "./first.xdl".into()),
        ("not.used".into(), "absent.xdl".into()),
    ]);
    let mut p = Project::default();
    let original = compare(&mut p, &files, &keys);
    let top = files.get_mut("Top.xdl").unwrap();
    let mut lines: Vec<_> = top.lines().collect();
    lines.swap(0, 1);
    *top = lines.join("\n") + "\n";
    let swapped = compare(&mut p, &files, &keys);
    assert_eq!(swapped.rebuilt, ["Top"]);
    for key in &swapped.reused {
        assert!(Arc::ptr_eq(
            &original.definitions[key],
            &swapped.definitions[key]
        ));
    }
    files.insert(
        "BaseCell.xdl".into(),
        files["BaseCell.xdl"].replace("!d", "d"),
    );
    let edited = compare(&mut p, &files, &keys);
    assert_eq!(edited.rebuilt, edited.order);
    assert_ne!(edited.dump(), swapped.dump());
}

#[test]
fn invalid_graphs_cannot_replace_the_last_valid_snapshot() {
    let files = files();
    let keys = Texts::from([("common.src".into(), "first.xdl".into())]);
    let mut p = Project::default();
    let good = compare(&mut p, &files, &keys);
    for (name, text, code) in [
        ("WrapCell.xdl", files["BaseCell.xdl"].clone(), "E_LIBRARY"),
        (
            "BaseCell.xdl",
            format!("import Math from \"second.xdl\"\n{}", files["BaseCell.xdl"]),
            "E_CYCLE",
        ),
        (
            "first.xdl",
            files["first.xdl"].replace("library Math", "library Wrong"),
            "E_IMPORT",
        ),
        (
            "WrapCell.xdl",
            files["WrapCell.xdl"].replace("First.Cell", "First.Hidden"),
            "E_VISIBILITY",
        ),
    ] {
        let mut bad = files.clone();
        bad.insert(name.into(), text);
        if code == "E_VISIBILITY" {
            bad.insert(
                "Hidden.xdl".into(),
                files["BaseCell.xdl"].replace("Cell", "Hidden"),
            );
            bad.insert(
                "first.xdl".into(),
                files["first.xdl"].replace('}', "private Hidden from \"Hidden.xdl\" }"),
            );
        }
        let hot = build(&mut p, &load(&bad, &keys), &keys).unwrap_err();
        let cold = build(&mut Project::default(), &bad, &keys).unwrap_err();
        assert_eq!(hot.code, code, "{hot:?}");
        assert_eq!(format!("{hot:?}"), format!("{cold:?}"));
        let recovered = compare(&mut p, &files, &keys);
        assert!(recovered.rebuilt.is_empty());
        assert!(Arc::ptr_eq(
            &good.definitions["Top"],
            &recovered.definitions["Top"]
        ));
    }
}
