#![cfg(feature = "experimental-data")]
use std::collections::BTreeMap;
use xdl::{
    compile,
    project::Project,
    sim::{Interpreter, Values},
};

fn reject(text: &str, code: &str) {
    let e = compile("bad.xdl", text, &Default::default()).unwrap_err();
    assert_eq!(e.code, code, "{text}: {e:?}");
    assert!(e.at.line > 0 && e.at.column > 0);
}

const PACKET:&str = "module Packet[W:pos=3](in d:uint[W], in k:Mode, out good:bit, out q:Word, out r:uint[W], out tag:bit) {
    enum Mode { Idle, Leading, Final }
    struct Pair { valid: bit, data: uint[W] }
    struct Word { mode: Mode, payload: Pair }
    let x=Pair(data=d,valid=k!=Mode.Idle)
    let y:Word=Word(payload=x,mode=k)
    drive q=y
    drive r=y.payload.data
    drive tag=y.payload.valid
    drive good=enum_valid(y.mode)
}";

#[test]
fn nested_layout_preserves_order_even_for_unassigned_codes() {
    let d = compile("Packet.xdl", PACKET, &Default::default()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for k in 0u32..4 {
        for v in 0u32..8 {
            let got = sim
                .step(&Values::from([
                    ("d".into(), v.into()),
                    ("k".into(), k.into()),
                ]))
                .unwrap()
                .after;
            let tag = u32::from(k != 0);
            assert_eq!(got["good"], u32::from(k < 3).into());
            assert_eq!(got["tag"], tag.into());
            assert_eq!(got["r"], v.into());
            assert_eq!(got["q"], (k * 16 + tag * 8 + v).into());
        }
    }
    for target in ["sv", "v", "rtlil", "gates"] {
        assert!(xdl::rtl::emit(&d, target, true)
            .unwrap()
            .contains("Packet.xdl"));
    }
}

#[test]
fn registers_need_typed_constants_and_keep_their_tag() {
    let src = "module R(in c:clock,in rst:bit,in v:bit,out q:uint[2]) {
        enum Mark { A, B }
        struct Word { kind: Mark, ok: bit }
        sync rising(c) reset high(rst){
            reg data:Word=Word(kind=Mark.B,ok=0)
            next data=v ? Word(kind=Mark.A,ok=v) : data
            drive q=pack(data)
        }
    }";
    let d = compile("R", src, &Default::default()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for (rst, v, want) in [(1u32, 1u32, 2u32), (0, 1, 1), (0, 0, 1), (1, 0, 2)] {
        let got = sim
            .step(&Values::from([
                ("v".into(), v.into()),
                ("rst".into(), rst.into()),
            ]))
            .unwrap()
            .after;
        assert_eq!(got["q"], want.into());
    }
    reject(&src.replace("ok=0", "ok=2"), "E_RANGE");
    reject(&src.replace("kind=Mark.B", "kind=1"), "E_TYPE");
    reject(&src.replace("ok=0", "ok=v"), "E_CONST");
}

#[test]
fn same_width_does_not_imply_interchangeability() {
    for (expression, code) in [
        ("a==b", "E_TYPE"),
        ("a==1", "E_TYPE"),
        ("enum_valid(p)", "E_TYPE"),
        ("a==Third.B", "E_FIELD"),
        ("a==A.Bad", "E_FIELD"),
        ("pack(a ? b : a)==0", "E_TYPE"),
        ("bit_at(p,0)", "E_TYPE"),
        ("pack(P(ok=0,ok=1))==0", "E_DUP"),
        ("pack(P(missing=0))==0", "E_FIELD"),
        ("pack(P(ok=0,extra=1))==0", "E_FIELD"),
        ("pack(P(ok=2))==0", "E_RANGE"),
        ("p.bad", "E_FIELD"),
        ("pack(p)==pack(q) ? p==q : 0", "E_TYPE"),
        ("pack(a +% a)==0", "E_TYPE"),
        ("pack(s ? a : b)==0", "E_TYPE"),
    ] {
        let text=format!("module T(in s:bit, in a:A, in b:B, in p:P, in q:Q, out y:bit) {{
            enum A {{ A,B }} enum B {{ A,B }} enum Third {{ C }} struct P {{ ok:bit }} struct Q {{ ok:bit }}
            drive y={expression} }}");
        reject(&text, code);
    }
    reject("module T(in v:A){enum A{X,X}}", "E_DUP");
    reject("module T(in v:A){struct A{x:A}}", "E_TYPE");
    reject("module T(in v:A){struct A{x:uint[1048577]}}", "E_LIMIT");
    reject("module T(in v:A,out q:A){enum A{X,Y} drive q=0}", "E_TYPE");
}

#[test]
fn one_bit_struct_is_still_a_word() {
    let d = compile(
        "P",
        "module P(in x:bit, out y:uint[1], out z:bit) {
        struct One { value:bit } let a=One(value=x) drive y=pack(a) drive z=a.value
    }",
        &Default::default(),
    )
    .unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for v in 0u32..2 {
        let got = sim
            .step(&Values::from([("x".into(), v.into())]))
            .unwrap()
            .after;
        assert_eq!(got["y"], v.into());
        assert_eq!(got["z"], v.into());
    }
}

#[test]
fn specialization_and_cached_binding_check_field_identity() {
    let parent =
        "module Top(in a:P,out q:bit){struct P{v:bit, k:bit} inst u=Pass(i=a) drive q=u.o.v}";
    let child = "module Pass(in i:P,out o:P){struct P{v:bit,k:bit} drive o=i}";
    let mut sources = BTreeMap::from([
        ("top".into(), parent.into()),
        ("child".into(), child.into()),
    ]);
    let mut p = Project::default();
    let initial = p
        .build(&sources, "top", &Default::default())
        .unwrap()
        .dump();
    for edit in [
        child.replace("v:bit,k:bit", "k:bit,v:bit"),
        child.replace('P', "Q").replace("Qass", "Pass"),
        child.replace("v:bit", "v:uint[1]"),
    ] {
        sources.insert("child".into(), edit);
        let err = p.build(&sources, "top", &Default::default()).unwrap_err();
        assert_eq!(err.code, "E_TYPE", "{err:?}");
        sources.insert("child".into(), child.into());
        assert_eq!(
            initial,
            p.build(&sources, "top", &Default::default())
                .unwrap()
                .dump()
        );
    }
}
#[cfg(feature = "experimental-functions")]
#[test]
fn named_values_cross_fn_scope_without_picking_up_outer_inputs() {
    let src = "module T(in x:A, in b:bit,out q:A){
        enum A{Idle,Busy} enum B{Idle,Busy}
        fn f(x:bit, y:A) -> A { let z:A=x ? A.Busy : y return z }
        drive q=f(b,x)
    }";
    compile("t", src, &Default::default()).unwrap();
    reject(&src.replace("f(b,x)", "f(b,B.Idle)"), "E_TYPE");
    reject(&src.replace("A.Busy", "B.Busy"), "E_TYPE");
    reject(&src.replace("-> A", "-> B"), "E_TYPE");
}
#[cfg(feature = "experimental-generate")]
#[test]
fn generated_values_cannot_lose_their_named_type() {
    let source = "module T[W:pos=4](in a:uint[W],out q:P){
        const N=W
        struct P { bits_in:uint[N] }
        for i in 2 { let part[i]=P(bits_in=a) }
        drive q=part[1]
    }";
    let d = compile("t", source, &Default::default()).unwrap();
    assert_eq!(
        xdl::dump(&d)["signals"]["q"]["layout"]["fields"][0]["width"],
        4
    );
    reject(&source.replace("out q:P", "out q:uint[W]"), "E_TYPE");
    reject(&source.replace("in a:uint[W]", "in a:uint[N]"), "E_NAME");
    let err = compile(
        "t",
        &source.replace("part[1]", "part[2]"),
        &Default::default(),
    )
    .unwrap_err();
    assert!(err.message.contains("part[2]"), "{err:?}");
    let bad = "module M(in c:clock,in rst:bit,out y:uint[1]){
        enum Mode{A,B} sync rising(c) reset high(rst){reg r:uint[1]=Mode.B next r=r drive y=r}
    }";
    reject(bad, "E_TYPE");
}
