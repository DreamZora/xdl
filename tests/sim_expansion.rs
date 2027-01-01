//! Resource and source-position boundaries for shared hierarchy reads.
use std::collections::BTreeMap;
use xumi::{
    ir::{Op, Role},
    project::{Build, Project},
    sim::Values,
};

fn build(top: &str, leaf: &str) -> Build {
    Project::default()
        .build(
            &BTreeMap::from([("main".into(), top.into()), ("child".into(), leaf.into())]),
            "main",
            &Values::new(),
        )
        .unwrap()
}

fn pins<const N: usize>(inputs: [(&str, u32); N]) -> Values {
    inputs
        .into_iter()
        .map(|(k, v)| (k.into(), v.into()))
        .collect()
}

#[test]
fn only_expression_operands_alias_and_forward_instances_are_distinct() {
    let b = build(
        "module Root(in x:uint[4],out a:uint[4],out b:uint[4],out copy:uint[4]){
        inst later=Leaf(x=first.y)
        inst first=Leaf(x=x)
        drive a=first.y
        drive b=later.y
        drive copy=first.y
    }",
        "module Leaf(in x:uint[4],out y:uint[4]){drive y=(x +% x) +% x}",
    );
    let plan = b.simulation_plan().unwrap();
    let d = plan.design();
    for input in ["first.x", "later.x"] {
        assert_eq!(
            d.nodes
                .iter()
                .filter(|n| matches!(&n.op,Op::Ref(name) if name == input))
                .count(),
            1
        );
    }
    let roots: Vec<_> = d
        .signals
        .iter()
        .filter_map(|s| match s.role {
            Role::Output { drive } => Some(d.nodes[drive].at.line),
            _ => None,
        })
        .collect();
    assert_eq!(roots, [4, 5, 6]);
    let mut sim = plan.interpreter().unwrap();
    #[cfg(feature = "llvm-orc")]
    let mut orc = plan.orc().unwrap();
    for x in 0..16 {
        let row = pins([("x", x)]);
        let expected = pins([("a", 3 * x % 16), ("b", 9 * x % 16), ("copy", 3 * x % 16)]);
        assert_eq!(sim.step(&row).unwrap().after, expected);
        #[cfg(feature = "llvm-orc")]
        assert_eq!(orc.step(&row).unwrap().after, expected);
    }
}

#[test]
fn unknown_write_enable_points_to_the_write_operand_after_repeated_reads() {
    let b = build(
        "module Root(in c:clock,in r:bit,out y:bit){
        sync rising(c) reset high(r){inst u=Leaf(c=c,r=r) drive y=u.y}
    }",
        "module Leaf(in c:clock,in r:bit,out y:bit){
        sync rising(c) reset high(r){
            ram data:uint[8] depth 1
            port q=read_now(data,0)
            let en=bit_at(q,0)
            let repeated=en | en
            write data(0,1,en)
            drive y=repeated
        }
    }",
    );
    let plan = b.simulation_plan().unwrap();
    let check = |mut sim: xumi::sim::EventInterpreter<'_>| {
        assert_eq!(sim.event(&pins([("c", 0), ("r", 0)])).unwrap()["y"], None);
        for _ in 0..2 {
            let error = sim.event(&pins([("c", 1), ("r", 0)])).unwrap_err();
            assert_eq!(error.code, "E_UNINITIALIZED");
            assert_eq!(
                (error.source.as_deref(), error.at.line, error.at.column),
                (Some("child"), 7, 28)
            );
            assert!(error
                .message
                .contains("unknown write enable for memory u.data"));
        }
    };
    check(plan.event_interpreter().unwrap());
    #[cfg(feature = "llvm-orc")]
    {
        check(plan.orc_events().unwrap());
        assert!(plan.has_orc_events());
        // A reset masks the write but does not initialize the asynchronous read.
        let mut jit = plan.orc().unwrap();
        let input = pins([("r", 1)]);
        let expected = plan.interpreter().unwrap().step(&input).unwrap_err();
        let error = jit.step(&input).unwrap_err();
        assert_eq!(error.code, "E_UNINITIALIZED");
        assert_eq!((error.at, error.message), (expected.at, expected.message));
    }
}

#[test]
fn simultaneous_edges_and_stopped_banks_preserve_independent_unknown_bits() {
    let b = build(
        "module Root(in ca:clock,in cb:clock,in va:uint[8] @a,in vb:uint[8] @b,
        in ma:uint[8] @a,in mb:uint[8] @b,out qa:uint[8] @a,out qb:uint[8] @b){
        domain a=rising(ca) reset none
        domain b=rising(cb) reset none
        sync a {inst left=Leaf(c=ca,x=va,m=ma) drive qa=left.y}
        sync b {inst right=Leaf(c=cb,x=vb,m=mb) drive qb=right.y}
    }",
        "module Leaf(in c:clock,in x:uint[8] @d,in m:uint[8] @d,out y:uint[8] @d){
        domain d=rising(c) reset none
        sync d {
            ram data:uint[8] depth 1
            port q=read_now(data,0)
            write data(0,x,1,m)
            drive y=(q & q) | q
        }
    }",
    );
    let plan = b.simulation_plan().unwrap();
    assert_eq!(plan.interpreter().err().unwrap().code, "E_TARGET");
    for _ in 0..2 {
        let mut events = plan.event_interpreter().unwrap();
        for (ca, cb, ma, mb, a, b) in [
            (0, 0, 255, 255, (0u32, 0u32), (0u32, 0u32)),
            (1, 1, 15, 240, (5, 15), (160, 240)),
            (0, 1, 255, 255, (5, 15), (160, 240)),
            (1, 1, 240, 255, (85, 255), (160, 240)),
            (0, 0, 255, 255, (85, 255), (160, 240)),
            (0, 1, 255, 15, (85, 255), (170, 255)),
        ] {
            let row = pins([
                ("ca", ca),
                ("cb", cb),
                ("ma", ma),
                ("mb", mb),
                ("va", 85),
                ("vb", 170),
            ]);
            let seen = events.event_bits(&row).unwrap();
            for (name, (value, known)) in [("qa", a), ("qb", b)] {
                assert_eq!(seen[name].value, value.into());
                assert_eq!(seen[name].known, known.into());
            }
        }
    }
}

#[test]
fn a_reference_clock_neither_supplies_data_nor_extends_a_sampling_domain() {
    let source = "module Root(in clk:clock,out q:bit){drive q=clk}";
    assert_eq!(
        xumi::compile("main", source, &Default::default())
            .unwrap_err()
            .code,
        "E_CLOCK"
    );

    let b = build(
        "module Root(in clk:clock,in extra:clock,in rst:reset,out y:bit @d){
            domain d=rising(clk) reset sync high(rst)
            sync d {reg v:bit=0 next v=!v drive y=v}
        }",
        "module Unused(in x:bit,out y:bit){drive y=x}",
    );
    let plan = b.simulation_plan().unwrap();
    assert_eq!(plan.interpreter().err().unwrap().code, "E_TARGET");
    #[cfg(feature = "llvm-orc")]
    assert_eq!(plan.orc().unwrap_err().code, "E_TARGET");
    plan.event_interpreter().unwrap();
}

#[test]
fn explicit_events_required_for_pure_register_clock_domains() {
    let b = build(
        "module Root(in ca:clock,in cb:clock,out a:bit @x,out b:bit @y){
        domain x=rising(ca) reset none
        domain y=falling(cb) reset none
        sync x {reg p:bit next p=1 drive a=p}
        sync y {reg q:bit next q=0 drive b=q}
    }",
        "module Unused(in z:bit,out q:bit){drive q=z}",
    );
    let plan = b.simulation_plan().unwrap();
    assert_eq!(plan.interpreter().err().unwrap().code, "E_TARGET");
    #[cfg(feature = "llvm-orc")]
    {
        let error = plan.orc().unwrap_err();
        assert_eq!(error.code, "E_TARGET");
        assert!(error.message.contains("ORC"));
        assert!(!plan.has_orc());
    }
    let mut events = plan.event_interpreter().unwrap();
    let start = events.event(&pins([("ca", 0), ("cb", 1)])).unwrap();
    assert_eq!((start["a"].clone(), start["b"].clone()), (None, None));
    let seen = events.event(&pins([("ca", 1), ("cb", 0)])).unwrap();
    assert_eq!(seen["a"], Some(1u32.into()));
    assert_eq!(seen["b"], Some(0u32.into()));
}

#[test]
#[ignore = "materializes the full hierarchy at the literal-sharing record guard"]
fn shared_literal_is_charged_once_even_in_a_diamond() {
    // Each leaf and branch costs eight non-literal records. The leaf's
    // single literal belongs to one definition reached by all 65536 leaves.
    let mut files = BTreeMap::from([(
        "0".into(),
        "module L0(in x:bit,out y:bit){drive y=!!!(x ^ 1)}".into(),
    )]);
    let mut project = Project::default();
    for extra in [7, 8, 7] {
        for depth in 1..=16 {
            let child = depth - 1;
            let negate = "!".repeat(if depth == 16 { extra } else { 0 });
            files.insert(
                depth.to_string(),
                format!(
                    "module L{depth}(in x:bit,out y:bit){{
                inst a=L{child}(x=x)
                inst b=L{child}(x=a.y)
                drive y={negate}b.y
            }}"
                ),
            );
        }
        let b = project.build(&files, "16", &Values::new()).unwrap();
        let result = b.simulation_design();
        if extra == 8 {
            let error = result.err().unwrap();
            assert_eq!(error.code, "E_TARGET");
            assert_eq!(error.source.as_deref(), Some("16"));
        } else {
            let model = result.unwrap();
            assert_eq!(
                model
                    .nodes
                    .iter()
                    .filter(|n| matches!(n.op, Op::Const(_)))
                    .count(),
                1
            );
        }
    }
}

#[test]
fn probes_sample_the_same_commit_and_leave_the_delivery_graph_alone() {
    let b = build(
        "module Root(in c:clock,in r:bit,in d:bit,out y:bit){
        sync rising(c) reset high(r){inst u=Leaf(c=c,r=r,d=d) drive y=u.y}
    }",
        "module Leaf(in c:clock,in r:bit,in d:bit,out y:bit){
        sync rising(c) reset high(r){
            reg q:bit=0
            let t=q ^ d
            next q=d
            drive y=!q
        }
    }",
    );
    let taps = ["Root.u.q", "Root.u.t", "Root.u.y", "Root.d", "Root.y"].map(String::from);
    let plan = b.probed_simulation_plan(&taps).unwrap();
    let mut events = plan.event_interpreter().unwrap();
    for (c, r) in [(0, 1), (1, 1), (0, 0)] {
        let (before, after) = events
            .event_phases(&pins([("c", c), ("r", r), ("d", 0)]))
            .unwrap();
        if r == 1 {
            assert_eq!(before["Root.u.q"], None);
        }
        if c == 1 {
            assert_eq!(after["Root.u.q"], Some(0u32.into()));
        }
    }
    let (before, after) = events
        .event_phases(&pins([("c", 1), ("r", 0), ("d", 1)]))
        .unwrap();
    let mut sim = plan.interpreter().unwrap();
    let reset = pins([("r", 1), ("d", 0)]);
    let load = pins([("r", 0), ("d", 1)]);
    sim.step(&reset).unwrap();
    let sample = sim.step(&load).unwrap();
    for (i, path) in taps.iter().enumerate() {
        let old = [0u32, 1, 1, 1, 1][i];
        let new = [1u32, 0, 0, 1, 0][i];
        assert_eq!(before[path], Some(old.into()));
        assert_eq!(after[path], Some(new.into()));
        assert_eq!(sample.before.as_ref().unwrap()[path], old.into());
        assert_eq!(sample.after[path], new.into());
    }
    #[cfg(feature = "llvm-orc")]
    {
        let mut jit = plan.orc().unwrap();
        jit.step(&reset).unwrap();
        assert_eq!(jit.step(&load).unwrap(), sample);
    }
    assert_eq!(
        b.simulation_plan()
            .unwrap()
            .interpreter()
            .unwrap()
            .outputs()
            .count(),
        1
    );
    for paths in [
        vec!["Root.u.no".into()],
        vec!["Root.c".into()],
        vec!["Root.y".into(); 2],
    ] {
        assert_eq!(
            b.probed_simulation_plan(&paths).unwrap_err().code,
            "E_PROBE"
        );
    }
}

#[test]
fn event_phases_retain_partial_unknowns_across_the_reset_edge() {
    let d = xumi::compile(
        "main",
        "module Root(in c:clock,in r:bit,in d:bit,out y:uint[2]){
        sync rising(c) reset high(r){reg q:bit=1 next q=d drive y=cat(q,d)}
    }",
        &Values::new(),
    )
    .unwrap();
    let mut sim = xumi::sim::EventInterpreter::new(&d).unwrap();
    sim.event(&pins([("c", 0), ("r", 1), ("d", 0)])).unwrap();
    let (before, after) = sim
        .event_bits_phases(&pins([("c", 1), ("r", 1), ("d", 1)]))
        .unwrap();
    assert_eq!(before["y"].known, 1u32.into());
    assert_eq!(before["y"].value, 1u32.into());
    assert_eq!(after["y"].known, 3u32.into());
    assert_eq!(after["y"].value, 3u32.into());
}
