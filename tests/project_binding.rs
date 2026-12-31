//! Elaborate fresh source snapshots. The expectations are independent of RTL and simulation.
use std::collections::BTreeMap;
use xumi::project::{Build, Project};

const PAIR: &str = include_str!("../examples/hierarchy/Pair.xum");
const LANE: &str = include_str!("../examples/hierarchy/Lane.xum");
const COUNTER: &str = include_str!("../examples/counter/next.xum");
const GATE: &str = "module Gate[W:pos=8, X:pos=W*2](in a:uint[W], out y:uint[W])
    where W <= 16
    where X == W * 2
    { drive y = a }";

fn build(top: &str, libs: &[(&str, &str)], params: &[(&str, u32)]) -> xumi::Result<Build> {
    let mut files = BTreeMap::from([("top.xum".into(), top.into())]);
    for &(path, text) in libs {
        files.insert(path.into(), text.into());
    }
    let overrides = params.iter().map(|&(k, v)| (k.into(), v.into())).collect();
    Project::default().build(&files, "top.xum", &overrides)
}

fn pair(top: &str, lane: &str, width: u32) -> xumi::Result<Build> {
    build(
        top,
        &[("lane.xum", lane), ("leaf.xum", COUNTER)],
        &[("W", width)],
    )
}

#[test]
fn forwarded_parameter_is_checked_at_the_child_with_the_call_path() {
    let valid = pair(PAIR, LANE, 32).unwrap();
    assert_eq!(valid.top, "Pair");
    assert_eq!(valid.definitions.len(), 5);
    for width in [32u32, 64] {
        for module in ["Counter", "Lane"] {
            let name = format!("{module}$W${width}");
            assert_eq!(
                valid.definitions[&name].design.parameters["W"],
                width.into()
            );
        }
    }
    let e = pair(PAIR, LANE, 33).unwrap_err();
    assert_eq!(e.code, "E_CONSTRAINT");
    assert_eq!(e.source.as_deref(), Some("lane.xum"));
    assert_eq!((e.at.line, e.at.column), (3, 3));
    for part in ["Pair.wide", "top.xum:8:14", "W <= 64", "66 <= 64"] {
        assert!(e.message.contains(part), "missing {part}: {e:?}");
    }
}

#[test]
fn where_operands_use_specialized_naturals_only() {
    let valid = build(GATE, &[], &[("W", 16)]).unwrap();
    assert_eq!(
        valid.definitions["Gate"].design.parameters["X"],
        32u32.into()
    );
    let more = GATE.replace(
        "where W <= 16",
        "where W != 0 where bits(W-1) < 4
        where X >= W+4*2 where exact_div(X,2) > (W-1)",
    );
    build(&more, &[], &[]).unwrap();
    for (name, value, line, actual) in [("W", 17, 2, "17 <= 16"), ("X", 15, 3, "15 == 16")] {
        let e = build(GATE, &[], &[(name, value)]).unwrap_err();
        assert_eq!(e.code, "E_CONSTRAINT");
        assert_eq!((e.at.line, e.at.column), (line, 5));
        assert!(e.message.contains(actual), "{e:?}");
    }
    for clause in [
        "a == 0",
        "bits(a) < 5",
        "(W < X) == 1",
        "1 <= W <= 16",
        "W == X ? W : X",
        "W = 8",
        "W",
        "X > exact_div(W,3)",
        "W < 1 - 2",
    ] {
        let e = build(&GATE.replace("W <= 16", clause), &[], &[]).unwrap_err();
        assert_eq!(
            (e.code, e.at.line, e.at.column),
            ("E_CONSTRAINT", 2, 5),
            "{clause}: {e:?}"
        );
    }
}

#[test]
fn pins_and_parameters_are_bound_by_name_and_checked_at_the_call() {
    for (old, new, code) in [
        ("W = 2 * W", "W = 2 * W, W = W", "E_DUP"),
        ("W = 2 * W", "X = 8", "E_PARAM"),
        ("W = 2 * W", "W = en_b", "E_CONST"),
        ("run = en_a", "data = en_a", "E_PORT"),
        ("run = en_a", "run = en_a, run = en_b", "E_DUP"),
        (", run = en_a", "", "E_PORT"),
        ("run = en_a", "run = 3", "E_RANGE"),
        ("run = en_b", "run = narrow.data", "E_TYPE"),
        ("wide.data", "wide.run", "E_NAME"),
        ("wide.data", "narrow.data", "E_TYPE"),
        ("clk = clk", "clk = en_b", "E_CLOCK"),
        ("rst = rst", "rst = en_a", "E_RESET"),
        ("clk = clk", "clk = !clk", "E_CLOCK"),
        ("rst = rst", "rst = !rst", "E_RESET"),
        ("rising(clk)", "falling(clk)", "E_CLOCK"),
        ("high(rst)", "low(rst)", "E_RESET"),
    ] {
        let e = pair(&PAIR.replace(old, new), LANE, 8).unwrap_err();
        assert_eq!(e.code, code, "{old} -> {new}: {e:?}");
    }
    let nested = LANE.replace("clear = 0", "typo = 0");
    let e = pair(PAIR, &nested, 8).unwrap_err();
    assert_eq!(e.code, "E_PORT");
    assert_eq!(e.source.as_deref(), Some("lane.xum"));
    assert_eq!(e.at.line, 5);
    assert!(e.message.contains("Pair.narrow.counter"), "{e:?}");
    assert!(e.message.contains("Counter$W$8"), "{e:?}");
}

#[test]
fn caller_scope_defaults_and_formal_order_determine_the_specialization() {
    let leaf = "module Block[Z:pos=3, A:pos=Z+1](in x:bit, out y:bit){drive y=x}";
    let top = "module T[Z:pos=2](in x:bit, out q:bit) {
        inst a=Block(x=x)
        let s=!a.y
        inst b=Block[A=Z*2, Z=Z+1](x=s)
        drive q=b.y
    }";
    let valid = build(top, &[("b", leaf)], &[]).unwrap();
    assert_eq!(valid.definitions.len(), 2);
    assert_eq!(
        valid.definitions["Block$Z$3$A$4"].design.parameters["A"],
        4u32.into()
    );
    for (old, new, code) in [
        ("x=x", "x=b.y", "E_COMB_LOOP"),
        ("x=x", "x=a.y", "E_COMB_LOOP"),
        ("inst b", "inst a", "E_DUP"),
        ("in x:bit", "in x:uint[1]", "E_TYPE"),
        ("b.y", "b.x", "E_NAME"),
    ] {
        let e = build(&top.replace(old, new), &[("b", leaf)], &[]).unwrap_err();
        assert_eq!(e.code, code, "{old} -> {new}: {e:?}");
    }
}

#[test]
fn combinational_children_use_the_enclosing_domain_even_with_release_chains() {
    let comb = "module Gate(in x:bit,out y:bit){drive y=!x}";
    let phases = include_str!("../examples/clocks/phases.xum");
    let async_reset = "module T(in c:clock, in r:reset, in x:bit @d, out q:bit @d){
        domain d=rising(c) reset async high(r)
        sync d { reg v:bit=0 next v=x drive q=v }
    }";
    let direct = async_reset.replace("next v=x", "inst u=Gate(x=x) next v=u.y");
    build(&direct, &[("gate", comb)], &[]).unwrap();
    let synchronized = async_reset.replace("async high", "async_sync high");
    for source in [phases, &synchronized] {
        let top = source
            .replace("next first = a", "inst u=Gate(x=a) next first=u.y")
            .replace("next v=x", "inst u=Gate(x=x) next v=u.y");
        let graph = build(&top, &[("gate", comb)], &[]).unwrap();
        let caller = &graph.root().design;
        let pin = caller.signals.iter().find(|s| s.name == "u.y").unwrap();
        assert_eq!(pin.domain, caller.instances[0].domain);
    }
    let top = "module T(in c:clock,in x:bit @d,out q:bit @d){
        domain d=rising(c) reset none
        sync d { inst u=TwoPhases(clk=c,a=x,b=x) drive q=u.a_q }
    }";
    assert_eq!(
        build(top, &[("child", phases)], &[]).unwrap_err().code,
        "E_CLOCK"
    );
}

#[test]
fn unreachable_bodies_are_skipped_but_all_module_names_must_be_unique() {
    let top = "module T(out q:bit){inst a=One() drive q=a.y}";
    let one = "module One(out y:bit){drive y=1}";
    let bad = "module Unused(out y:bit){drive y=";
    let valid = build(top, &[("a", one), ("b", bad)], &[]).unwrap();
    assert_eq!(valid.definitions.len(), 2);
    let duplicate = build(top, &[("a", one), ("b", one)], &[]).unwrap_err();
    assert_eq!(duplicate.code, "E_MODULE");
    let missing = build(top, &[("b", bad)], &[]).unwrap_err();
    assert_eq!(missing.code, "E_MODULE");
    for part in ["T.a", "One"] {
        assert!(missing.message.contains(part), "{missing:?}");
    }
}

#[test]
fn cycles_are_rejected_even_if_the_parameter_would_change() {
    let a = "module A[W:pos=1](out q:bit){inst b=B[W=W]() drive q=b.q}";
    let b = "module B[W:pos=1](out q:bit){inst a=A[W=W+1]() drive q=a.q}";
    let e = build(a, &[("b.xum", b)], &[]).unwrap_err();
    assert_eq!(e.code, "E_CYCLE");
    assert_eq!(e.source.as_deref(), Some("b.xum"));
    assert!(e.message.contains("A.b.a"), "{e:?}");
}

#[test]
fn a_clocked_child_requires_a_compatible_parent_even_with_all_pins_supplied() {
    let delay = "module Delay(in c:clock,in d:bit @a,out q:bit @a){
        domain a=rising(c) reset none
        sync a { reg v:bit next v=d drive q=v }
    }";
    let libs = [("delay.xum", delay)];
    for (body, code) in [
        ("inst u=Delay(c=clk,d=x) drive y=u.q", "E_CLOCK"),
        (
            "sync rising(clk) reset high(r){ inst u=Delay(c=clk,d=x) drive y=u.q }",
            "E_RESET",
        ),
    ] {
        let parent = format!("module Top(in clk:clock,in r:reset,in x:bit,out y:bit){{ {body} }}");
        let e = build(&parent, &libs, &[]).unwrap_err();
        assert_eq!(e.code, code, "{e:?}");
    }
}
