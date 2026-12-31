#![cfg(feature = "llvm-orc")]
//! A child can keep its full carry. Losing it must point to the child source.
use std::collections::BTreeMap;
use xumi::project::Project;

#[test]
fn wide_child_keeps_source_and_instance_when_the_plan_is_shared() {
    let leaf = "module Leaf[W:pos=128](in x:uint[W],out y:bit) {
    let wide = x +& x
    drive y = bit_at(wide,W)
}";
    let files = BTreeMap::from([
        (
            "top.xum".into(),
            "module Top(in x:uint[128],out y:bit) {inst c = Mid(x=x) drive y = c.y}".into(),
        ),
        (
            "mid.xum".into(),
            "module Mid(in x:uint[128],out y:bit) {inst d = Leaf(x=x) drive y = d.y}".into(),
        ),
        ("leaf.xum".into(), leaf.into()),
    ]);
    let mut broken = files.clone();
    broken.insert("leaf.xum".into(), leaf.replace("+&", "+%"));
    let mut project = Project::default();
    for cached in [false, true] {
        let build = project
            .build(&files, "top.xum", &Default::default())
            .unwrap();
        let plan = build.simulation_plan().unwrap();
        assert_eq!(plan.has_orc(), cached);
        assert_eq!(plan.has_orc_events(), cached);
        let mut sim = plan.orc().unwrap();
        let mut events = plan.orc_events().unwrap();
        let mut interpreter = plan.interpreter().unwrap();
        for (x, carry) in [(u128::MAX, 1u32), (u128::MAX >> 1, 0)] {
            let row = BTreeMap::from([("x".into(), x.into())]);
            assert_eq!(interpreter.step(&row).unwrap().after["y"], carry.into());
            assert_eq!(sim.step(&row).unwrap().after["y"], carry.into());
            assert_eq!(events.event(&row).unwrap()["y"], Some(carry.into()));
        }
        let e = project
            .build(&broken, "top.xum", &Default::default())
            .err()
            .unwrap();
        assert_eq!(e.code, "E_RANGE");
        assert_eq!(e.source.as_deref(), Some("leaf.xum"));
        assert_eq!((e.at.line, e.at.column), (3, 15));
        let context = e.context.unwrap();
        assert_eq!(context.instance.as_deref(), Some("Top.c.d"));
        assert_eq!(context.parameters.unwrap()["W"], 128u32.into());
    }
}
