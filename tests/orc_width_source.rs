#![cfg(feature = "llvm-orc")]
//! Rejection of wide intermediates must point to the original child source.
use std::collections::BTreeMap;
use xdl::project::Project;

#[test]
fn wide_child_keeps_source_and_instance_when_the_plan_is_shared() {
    let files = BTreeMap::from([
        ("top.xdl".into(), "module Top(in x:uint[128],out y:bit) {inst c = Mid(x=x) drive y = c.y}".into()),
        ("mid.xdl".into(), "module Mid(in x:uint[128],out y:bit) {inst d = Leaf(x=x) drive y = d.y}".into()),
        ("leaf.xdl".into(), "module Leaf[W:pos=128](in x:uint[W],out y:bit) {\n\n\n\n let wide = x +& x\n drive y = bit_at(wide,W) }".into()),
    ]);
    let mut project = Project::default();
    for _ in 0..2 {
        let build = project
            .build(&files, "top.xdl", &Default::default())
            .unwrap();
        let plan = build.simulation_plan().unwrap();
        let e = plan.orc().unwrap_err();
        let event_error = plan.orc_events().err().unwrap();
        assert_eq!(event_error.code, e.code);
        assert_eq!(event_error.source, e.source);
        assert_eq!(event_error.at, e.at);
        assert_eq!(
            event_error.context.unwrap().instance.as_deref(),
            Some("Top.c.d")
        );
        assert!(!plan.has_orc_events());
        assert_eq!(e.code, "E_TARGET");
        assert_eq!(e.source.as_deref(), Some("leaf.xdl"));
        assert_eq!((e.at.line, e.at.column), (5, 6));
        let context = e.context.unwrap();
        assert_eq!(context.instance.as_deref(), Some("Top.c.d"));
        assert_eq!(context.parameters.unwrap()["W"], 128u32.into());
        assert!(!plan.has_orc());
        let mut interpreter = plan.interpreter().unwrap();
        let row = BTreeMap::from([("x".into(), u128::MAX.into())]);
        assert_eq!(interpreter.step(&row).unwrap().after["y"], 1u32.into());
    }
}
