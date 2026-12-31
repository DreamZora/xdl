//! The same in-memory project receives a complete source snapshot on each edit.
use std::collections::BTreeMap;
use std::sync::Arc;
use xumi::project::Project;

type Files = BTreeMap<String, String>;
const LEAF: &str = "module Leaf(in d:bit,out q:bit){ drive q=0 }";
const TOP: &str = "module Top(out y:bit){ inst u=Wrap(d=u.q) drive y=u.q }";

#[test]
fn mixed_header_and_body_edits_preserve_first_error_and_rollback() {
    let wrap = "module Wrap(in d:bit,out q:bit){ let v=i.q inst i=Leaf(d=d) drive q=v }";
    let base = Files::from([
        ("a".into(), TOP.into()),
        ("b".into(), wrap.into()),
        ("c".into(), LEAF.into()),
    ]);
    let mut project = Project::default();
    let build = |p: &mut Project, files: &Files| p.build(files, "a", &Default::default());
    let good = build(&mut project, &base).unwrap();

    // Source comparison visits Leaf before Wrap. A later header conflict must win
    // over the new feedback path and use the original file order.
    let mut edit = base.clone();
    edit.insert("c".into(), LEAF.replace("q=0", "q=d"));
    for (text, code, source) in [
        (wrap.replace("Wrap", "Top"), "E_MODULE", "b"),
        (format!("import missing.lib\n{wrap}"), "E_IMPORT", "b"),
        (wrap.to_owned(), "E_COMB_LOOP", "a"),
    ] {
        edit.insert("b".into(), text);
        let hot = build(&mut project, &edit).unwrap_err();
        let cold = build(&mut Project::default(), &edit).unwrap_err();
        assert_eq!((hot.code, hot.source.as_deref()), (code, Some(source)));
        assert_eq!(format!("{hot:?}"), format!("{cold:?}"));
        let back = build(&mut project, &base).unwrap();
        assert!(back.rebuilt.is_empty() && !back.timing_rebound);
        assert_eq!(back.reused, good.order);
        assert!(Arc::ptr_eq(
            &back.definitions["Top"],
            &good.definitions["Top"]
        ));
    }
    edit.insert("c".into(), LEAF.replace("q=0", "q=1"));
    let changed = build(&mut project, &edit).unwrap();
    assert_ne!(changed.dump(), good.dump());
    assert_eq!(
        changed.dump(),
        build(&mut Project::default(), &edit).unwrap().dump()
    );
}

#[test]
fn partial_arguments_recompute_dependent_defaults_after_an_explicit_build() {
    let src = Files::from([(
        "t".into(),
        "module T[A:pos=2,B:pos=A*2](out y:uint[B]){drive y=A}".into(),
    )]);
    let mut project = Project::default();
    for (args, width) in [
        (vec![("A", 3u32), ("B", 7)], 7u32),
        (vec![("A", 3)], 6),
        (vec![("A", 3), ("B", 6)], 6),
        (vec![], 4),
    ] {
        let params = args
            .into_iter()
            .map(|(k, v)| (k.into(), v.into()))
            .collect();
        let hot = project.build(&src, "t", &params).unwrap();
        let cold = Project::default().build(&src, "t", &params).unwrap();
        assert_eq!(hot.root().design.parameters["B"], width.into());
        assert_eq!(hot.signature(), cold.signature());
    }
}

#[test]
fn swapping_bindings_with_identical_text_inputs_can_close_a_loop() {
    let top = "import left.lib as L\nimport right.lib as R\n\
               module Top(out y:bit){inst u=L.Leaf(d=u.q) drive y=u.q}";
    let mut files = Files::from([("top".into(), top.into())]);
    for (dir, leaf) in [("a", LEAF.to_owned()), ("b", LEAF.replace("q=0", "q=d"))] {
        files.insert(
            format!("{dir}/i.xum"),
            r#"library Lib { export Leaf from "leaf.xum" }"#.into(),
        );
        files.insert(format!("{dir}/leaf.xum"), leaf);
    }
    let build = |p: &mut Project, a: &str, b: &str| {
        let roots = Files::from([
            ("left.lib".into(), a.into()),
            ("right.lib".into(), b.into()),
        ]);
        p.build_with_libraries(&files, "top", &BTreeMap::new(), &[], &Files::new(), &roots)
    };
    let mut project = Project::default();
    let good = build(&mut project, "a/i.xum", "b/i.xum").unwrap();
    let hot = build(&mut project, "b/i.xum", "a/i.xum").unwrap_err();
    let cold = build(&mut Project::default(), "b/i.xum", "a/i.xum").unwrap_err();
    assert_eq!(hot.code, "E_COMB_LOOP");
    assert_eq!(hot.message, cold.message);
    assert!(hot.message.contains("b/leaf.xum"));
    assert_eq!(
        build(&mut project, "a/i.xum", "b/i.xum").unwrap().reused,
        good.order
    );
}
