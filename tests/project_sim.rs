use std::collections::BTreeMap;
use xumi::{
    ir::Role,
    project::{Build, Project},
    sim::{EventInterpreter, Interpreter, Values},
};

fn project(top: &str, child: &str) -> Build {
    Project::default()
        .build(
            &BTreeMap::from([
                ("top.xum".into(), top.into()),
                ("leaf.xum".into(), child.into()),
            ]),
            "top.xum",
            &Default::default(),
        )
        .unwrap()
}

fn pins(pairs: &[(&str, u32)]) -> Values {
    pairs.iter().map(|&(k, v)| (k.into(), v.into())).collect()
}

#[test]
fn sibling_and_parent_registers_all_sample_the_old_state() {
    let build = project(
        "module Pipeline(in c:clock,in r:reset,in x:bit,out taps:uint[3]){
            sync falling(c) reset low(r) {
                reg last:bit=0
                inst a=EdgeSample(clk=c,rst_n=r,enable=1,d=x)
                let middle=a.q
                inst b=EdgeSample(clk=c,rst_n=r,d=middle,enable=1)
                next last=b.q
                drive taps=cat(a.q,cat(b.q,last))
            }
        }",
        include_str!("../examples/clocks/falling.xum"),
    );
    // The two instances share a definition, never mutable state.
    assert_eq!(build.definitions.len(), 2);
    let root = &build.root().design;
    assert!(matches!(Interpreter::new(root), Err(e) if e.code=="E_TARGET"));
    assert!(matches!(EventInterpreter::new(root), Err(e) if e.code=="E_TARGET"));
    let model = build.simulation_design().unwrap();
    assert!(model.instances.is_empty());
    let names = model
        .signals
        .iter()
        .filter_map(|s| matches!(s.role, Role::Reg { .. }).then_some(s.name.as_str()))
        .collect::<Vec<_>>();
    assert_eq!(names, ["a.sample", "b.sample", "last"]);
    let mut sim = Interpreter::new(&model).unwrap();
    let mut previous = None;
    for (r, x, expected) in [(0, 1, 0), (1, 1, 4), (1, 0, 2), (1, 0, 1), (0, 1, 0)] {
        let sample = sim.step(&pins(&[("r", r), ("x", x)])).unwrap();
        assert_eq!(sample.before, previous);
        assert_eq!(sample.after, pins(&[("taps", expected)]));
        previous = Some(sample.after);
    }
    let mut fresh = Interpreter::new(&model).unwrap();
    assert_eq!(
        fresh.step(&pins(&[("r", 1), ("x", 0)])).unwrap_err().code,
        "E_UNINITIALIZED"
    );
}

#[test]
fn combinational_calls_resolve_previous_lets_and_keep_operator_widths() {
    let build = project(
        "module Top(in x:uint[4],out y:uint[4],out z:bit) {
            let forward=x +% 2
            inst a=Adder[W=4](a=forward,b=x,cin=0)
            inst b=Adder[W=4](a=a.sum_out,b=x,cin=a.carry)
            drive y=b.sum_out
            drive z=b.carry
        }",
        include_str!("../examples/adder/next.xum"),
    );
    let model = build.simulation_design().unwrap();
    let mut sim = Interpreter::new(&model).unwrap();
    for x in 0..16 {
        let a = (x + 2) % 16 + x;
        let b = a % 16 + x + a / 16;
        let sample = sim.step(&pins(&[("x", x)])).unwrap();
        assert!(sample.before.is_none());
        assert_eq!(sample.after, pins(&[("y", b % 16), ("z", b / 16)]));
    }
}

#[test]
fn named_child_uses_actual_clock_and_propagates_unknown_bits() {
    let build = project(
        "module Top(in sys:clock,in x:bit @outer,out y:bit @outer){
            domain outer=falling(sys) reset none
            sync outer {
                inst a=Delay(c=sys,d=x)
                inst b=Delay(c=sys,d=a.q)
                drive y=b.q
            }
        }",
        "module Delay(in c:clock,in d:bit @inner,out q:bit @inner){
            domain inner=falling(c) reset none
            sync inner { reg v:bit next v=d drive q=v }
        }",
    );
    let model = build.simulation_design().unwrap();
    let mut sim = EventInterpreter::new(&model).unwrap();
    for (sys, x, y) in [
        (1, 1, None),
        (0, 1, None),
        (1, 0, None),
        (0, 0, Some(1u32)),
        (1, 1, Some(1)),
        (0, 1, Some(0)),
    ] {
        let observed = sim.event(&pins(&[("sys", sys), ("x", x)])).unwrap();
        assert_eq!(observed["y"], y.map(Into::into));
    }
}

#[test]
fn exponential_fanout_fails_before_materializing_the_model() {
    let mut sources = BTreeMap::from([(
        "leaf".into(),
        "module M0(in x:bit,out y:bit){drive y=x}".into(),
    )]);
    for i in 1..=40 {
        let prev = i - 1;
        sources.insert(
            i.to_string(),
            format!(
                "module M{i}(in x:bit,out y:bit){{
                inst left=M{prev}(x=x)
                inst right=M{prev}(x=x)
                drive y=left.y & right.y
            }}"
            ),
        );
    }
    let build = Project::default()
        .build(&sources, "40", &Default::default())
        .unwrap();
    assert_eq!(build.definitions.len(), 41);
    assert_eq!(build.simulation_design().unwrap_err().code, "E_TARGET");
}

#[test]
fn oversized_child_value_points_to_the_child_definition() {
    let build = project(
        "module Top(in x:bit,out y:bit) {
            inst u=Wide(x=x)
            drive y=u.y
        }",
        "module Wide(in x:bit,out y:bit,out ignored:uint[1048577]) {
            drive y=x
            drive ignored=0
        }",
    );
    let error = build.simulation_design().unwrap_err();
    assert_eq!(error.code, "E_TARGET");
    assert_eq!(error.source.as_deref(), Some("leaf.xum"));
    assert_eq!(error.at.line, 3);
    assert!(error.message.contains("Wide"));
}

#[test]
fn long_chain_replays_after_a_cache_hit() {
    let mut sources = BTreeMap::from([(
        "leaf".into(),
        "module M0(in x:bit,out y:bit){drive y=!x}".into(),
    )]);
    for i in 1..=255 {
        let prev = i - 1;
        sources.insert(
            i.to_string(),
            format!(
                "module M{i}(in x:bit,out y:bit){{
                inst u=M{prev}(x=x)
                drive y=u.y
            }}"
            ),
        );
    }
    let mut project = Project::default();
    for rebuilt in [256, 0] {
        let build = project.build(&sources, "255", &Default::default()).unwrap();
        assert_eq!(build.rebuilt.len(), rebuilt);
        let design = build.simulation_design().unwrap();
        let mut sim = Interpreter::new(&design).unwrap();
        for v in 0..=1 {
            assert_eq!(
                sim.step(&pins(&[("x", v)])).unwrap().after,
                pins(&[("y", 1 - v)])
            );
        }
    }
}
