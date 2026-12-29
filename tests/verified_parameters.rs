//! Coverage is local to one specialization, not the definition's previous owner.
use std::collections::BTreeMap;
use xdl::{compile_with_timing, project::Project};

#[test]
fn coverage_uses_effective_values_and_checks_unused_alternatives() {
    fn compile(coverage: &str) -> xdl::Result<xdl::Compilation> {
        let text = format!(
            "module M[A: pos = 2, B: pos = A + 1](in d: bit, out q: bit)
            where B > A {coverage} {{
                drive q = d }}"
        );
        compile_with_timing("Unit.xdl", &text, &BTreeMap::new(), &[])
    }
    let plain = compile("").unwrap();
    assert!(plain.notices.is_empty());
    for predicate in ["A == 2, B == 3", "A != 1, B > 2", "A >= 2, B < 4, B <= 3"] {
        let unit = compile(&format!("@verified(A == 1) @verified({predicate})")).unwrap();
        assert!(unit.notices.is_empty());
    }
    let missed = compile("@verified(A == 2, B != 3) @verified(A > 2)").unwrap();
    assert_eq!(missed.notices.len(), 1);
    let notice = &missed.notices[0];
    assert_eq!(notice.module, "M");
    assert_eq!(notice.instance, "M");
    assert_eq!(notice.source, "Unit.xdl");
    assert_eq!(notice.parameters["B"], 3u32.into());
    assert_eq!(notice.code, "N_UNVERIFIED_PARAMS");
    assert_eq!(xdl::dump(&plain.design), xdl::dump(&missed.design));

    for typo in [
        "@verified(A == 2) @verified(C == 3)",
        "@verified(A < 1, d != 0)",
    ] {
        let err = compile(typo).unwrap_err();
        assert_eq!(err.code, "E_VERIFIED");
        assert!(err.message.contains("declared module parameter"));
    }
}

#[test]
fn retained_child_reports_its_current_path_and_coverage() {
    let mut project = Project::default();
    let mut sources = BTreeMap::from([
        (
            "Leaf.xdl".into(),
            "module Leaf[W: pos = 1](in d:bit, out q:bit)
            @verified(W == 2) { drive q = d }"
                .to_string(),
        ),
        (
            "Stage.xdl".into(),
            "module Stage(in d:bit, out q:bit) {
            inst leaf = Leaf(d=d)
            drive q = leaf.q
        }"
            .into(),
        ),
        (
            "Top.xdl".into(),
            "module Top(in d:bit, out q:bit) {
            inst orig = Stage(d=d)
            drive q = orig.q
        }"
            .into(),
        ),
    ]);
    let first = project
        .build(&sources, "Top.xdl", &BTreeMap::new())
        .unwrap();
    sources.insert(
        "Top.xdl".into(),
        sources["Top.xdl"].replace("orig", "changed"),
    );
    let moved = project
        .build(&sources, "Top.xdl", &BTreeMap::new())
        .unwrap();
    assert_eq!(moved.reused.len(), 2);
    assert_eq!(moved.notices()[0].instance, "Top.changed.leaf");

    let update = sources["Leaf.xdl"].replace("W == 2", "W == 1");
    sources.insert("Leaf.xdl".into(), update);
    let covered = project
        .build(&sources, "Top.xdl", &BTreeMap::new())
        .unwrap();
    assert!(covered.notices().is_empty());
    assert_eq!(first.notices()[0].instance, "Top.orig.leaf");
    assert_eq!(moved.notices()[0].instance, "Top.changed.leaf");
}
