#![cfg(all(feature = "pure-functions", feature = "named-data"))]

use std::collections::BTreeMap;
use xumi::{
    compile,
    project::Project,
    sim::{Interpreter, Values},
};

const PICK: &str = "module choose(in x:Item,in y:Item,in bad:Other,in use_x:bit,out q:Item) {
    struct Item { data:uint[4] }
    struct Other { data:uint[4] }
    fn pick[T:type](s:bit,a:T,b:T)->T { return s ? a : b }
    drive q = pick[T=Item](use_x,x,y)
}";

fn reject(text: &str, code: &str, token: &str) {
    let err = compile("test.xum", text, &Values::new()).unwrap_err();
    let at = err.at;
    assert_eq!(err.code, code, "{text}: {err:?}");
    let line = text.lines().nth(at.line - 1).unwrap();
    assert_eq!(
        &line[at.column - 1..at.end_column - 1],
        token,
        "{text}: {err:?}"
    );
}

#[test]
fn explicit_types_are_checked_at_every_call() {
    // A previously missing type argument now has a unique input witness.
    // Another named layout of the same width must still fail.
    let inferred = PICK.replace("[T=Item]", "");
    compile("inferred", &inferred, &Values::new()).unwrap();
    reject(
        &inferred.replace("use_x,x,y", "use_x,x,bad"),
        "E_TYPE",
        "bad",
    );
    for (before, after, code, token) in [
        ("[T=Item]", "[Q=Item]", "E_PARAM", "Q"),
        ("[T=Item]", "[T=Item,T=Other]", "E_DUP", "T"),
        ("[T=Item]", "[T=clock]", "E_TYPE", "clock"),
        ("[T=Item]", "[T=bad]", "E_TYPE", "bad"),
        ("[T=Item]", "[T=uint[0]]", "E_RANGE", "0"),
        ("[T=Item]", "[T=uint[1048577]]", "E_LIMIT", "T"),
        ("[T=Item]", "[T=uint[use_x]]", "E_CONST", "use_x"),
        ("pick[T=Item]", "typo[T=Item]", "E_CALL", "typo"),
        ("use_x,x,y", "use_x,x,bad", "E_TYPE", "bad"),
        ("use_x,x,y", "use_x,x,pack(y)", "E_TYPE", "pack"),
        ("use_x,x,y", "use_x,x", "E_CALL", "pick"),
        ("T:type", "T:type(word)", "E_CONSTRAINT", "T"),
        ("T:type", "T:type(unknown)", "E_CONSTRAINT", "unknown"),
        ("T:type", "T:type,T:type", "E_DUP", "T"),
    ] {
        reject(&PICK.replace(before, after), code, token);
    }
}

#[test]
fn unused_bodies_are_closed_opaque_and_acyclic() {
    for (f, code, token) in [
        ("fn f[T:type](a:T)->T{return x}", "E_NAME", "x"),
        ("fn f[T:type](a:T)->T{return 0}", "E_TYPE", "0"),
        ("fn f[T:type,U:type](a:T)->U{return a}", "E_TYPE", "a"),
        ("fn f[T:type](a:T)->bit{return a.key}", "E_FIELD", "key"),
        ("fn f[T:type(word)](a:T)->T{return a +% a}", "E_TYPE", "+%"),
        ("fn f[T:type](a:T)->uint[1]{return pack(a)}", "E_TYPE", "a"),
        (
            "fn f[T:type](a:T)->uint[$packed_width(T)]{return 0}",
            "E_TYPE",
            "T",
        ),
        ("fn f[T:type](T:T)->T{return T}", "E_DUP", "T"),
        ("fn f[T:type](a:T)->T{return f[T=T](a)}", "E_RECURSION", "f"),
        (
            "fn f[T:type](a:T)->T{return g[P=T](a)} fn g[P:type(word)](v:P)->P{return v}",
            "E_CONSTRAINT",
            "P",
        ),
        (
            "fn f[T:type](a:T)->T{return a} fn g(a:T)->T{return a}",
            "E_SYNTAX",
            "T",
        ),
    ] {
        reject(
            &format!("module m(in x:bit,out q:bit){{ {f} drive q=x }}"),
            code,
            token,
        );
    }
}

#[test]
fn a_forwarded_word_can_widen_without_touching_a_record_or_enum() {
    let source = "module m[W:pos=3](
        in keep:bit,in v:sint[W],in item:Item,
        out pulse:bit,out q:sint[W],out negative:bit,out data:uint[4],out marker:Mode,out named:Mode
    ) {
        enum Mode { first, zero, last }
        struct Item { value:uint[4] }
        fn keep_if[T:type](s:bit,x:T)->T{ return s ? x : T.zero }
        fn choose[P:type(sint)](s:bit,x:P)->P {
            let v:P = forward[V=P](s,x)
            return v
        }
        fn forward[V:type(word)](s:bit,x:V)->V { return keep_if[T=V](s,x) }
        let selected = choose[P=sint[W]](keep,v)
        let packet = keep_if[T=Item](keep,item)
        drive pulse = forward[V=bit](keep,1)
        drive q = selected
        drive negative = selected < 0
        drive data = packet.value
        drive marker = keep_if[T=Mode](keep,Mode.last)
        drive named = Mode.zero
    }";
    let mut project = Project::default();
    for width in [1u32, 65, 3, 1] {
        let params = Values::from([("W".into(), width.into())]);
        let files = BTreeMap::from([("m.xum".to_owned(), source.to_owned())]);
        let hot = project.build(&files, "m.xum", &params).unwrap();
        let cold = Project::default().build(&files, "m.xum", &params).unwrap();
        assert_eq!(hot.dump(), cold.dump());
        for fmt in ["sv", "v", "rtlil", "gates"] {
            assert_eq!(
                hot.rtl(fmt, true, false).unwrap(),
                cold.rtl(fmt, true, false).unwrap()
            );
        }
        let mut sim = Interpreter::new(&hot.root().design).unwrap();
        let sign = 1u128 << (width - 1);
        for keep in [0u8, 1] {
            let inputs = Values::from([
                ("keep".into(), keep.into()),
                ("v".into(), sign.into()),
                ("item".into(), 13u8.into()),
            ]);
            let got = sim.step(&inputs).unwrap().after;
            assert_eq!(got["q"], (sign * u128::from(keep)).into());
            assert_eq!(got["negative"], keep.into());
            assert_eq!(got["pulse"], keep.into());
            assert_eq!(got["data"], (13 * keep).into());
            assert_eq!(got["marker"], (2 * keep).into());
            assert_eq!(got["named"], 1u8.into());
        }
        let bad = BTreeMap::from([(
            "m.xum".to_owned(),
            source.replace("choose[P=sint", "choose[P=uint"),
        )]);
        assert_eq!(
            project.build(&bad, "m.xum", &params).unwrap_err().code,
            "E_CONSTRAINT"
        );
        assert_eq!(
            project.build(&files, "m.xum", &params).unwrap().dump(),
            cold.dump()
        );
    }
}

#[cfg(feature = "static-generate")]
#[test]
fn array_payloads_and_loop_local_widths_remain_distinct() {
    let source = "module m(in x:uint[3],in y:Row,out q:uint[3],out pixel:uint[2]) {
        array Row[2]:uint[2]
        fn identity[T:type](v:T)->T {return v}
        for i in 3 {
            let piece[i]=identity[T=uint[i+1]](slice(x,i,0))
        }
        let viewed=identity[T=Row](y)
        drive q=piece[2]
        drive pixel=viewed[1]
    }";
    let d = compile("m.xum", source, &Values::new()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for i in 0..16u8 {
        let got = sim
            .step(&Values::from([
                ("x".into(), (i & 7).into()),
                ("y".into(), i.into()),
            ]))
            .unwrap()
            .after;
        assert_eq!(got["q"], (i & 7).into());
        assert_eq!(got["pixel"], (i >> 2).into());
    }
}

#[test]
fn module_bindings_and_equal_carriers_cannot_leak_between_calls() {
    let top = "module top(in x:uint[4],in y:uint[4],out q:uint[4]){
        inst u=pair[A=uint[4],B=uint[4]](x=x,y=y)
        drive q=u.q
    }";
    let child = "module pair[A:type,B:type](in x:A,in y:B,out q:B){
        fn last[Z:type(word), D:type](a:Z,b:D)->D { return b }
        drive q=last[D=B,Z=A](x,y)
    }";
    let mut project = Project::default();
    let build = |p: &mut Project, text: &str| {
        p.build(
            &BTreeMap::from([
                ("top.xum".to_owned(), top.to_owned()),
                ("pair.xum".to_owned(), text.to_owned()),
            ]),
            "top.xum",
            &Values::new(),
        )
    };
    let expected = build(&mut project, child).unwrap().dump();
    let e = build(&mut project, &child.replace("(x,y)", "(x,x)")).unwrap_err();
    assert_eq!(e.code, "E_TYPE");
    assert_eq!(e.context.unwrap().instance.as_deref(), Some("top.u"));
    assert_eq!(build(&mut project, child).unwrap().dump(), expected);
}

#[test]
fn both_type_and_data_arguments_share_the_parser_depth_limit() {
    let check = |n, open: &str, close: &str| {
        let text = format!(
            "module m(in a:bit,out q:bit){{fn relay[T:type](v:T)->T{{return v}} drive q={}a{} }}",
            open.repeat(n),
            close.repeat(n)
        );
        compile("depth.xum", &text, &Values::new())
    };
    check(96, "relay[T=bit](", ")").unwrap();
    assert_eq!(
        check(96, "relay[T=uint[", "]](1)").unwrap_err().code,
        "E_CONST"
    );
    for (open, close) in [("relay[T=bit](", ")"), ("relay[T=uint[", "]](1)")] {
        assert_eq!(check(1024, open, close).unwrap_err().code, "E_LIMIT");
    }
}

#[test]
fn a_graph_of_generic_calls_shares_the_expansion_budget() {
    let mut body = String::from("fn f0[T:type](v:T)->T{return v}");
    for i in 1..=32 {
        let n = i - 1;
        body.push_str(&format!(
            " fn f{i}[T:type](v:T)->T{{return 1 ? f{n}[T=T](v) : f{n}[T=T](v)}}"
        ));
    }
    let text = format!("module m(in a:bit,out q:bit){{{body} drive q=a}}");
    let e = compile("expanded.xum", &text, &Values::new()).unwrap_err();
    assert_eq!(e.code, "E_LIMIT");
    assert!(e.message.contains("function expansion"));
}
