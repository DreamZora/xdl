//! Module-local functions are checked before use, in a closed environment.
use xdl::{compile, syntax};

const GREATER: &str = "module P[W:pos=4](in a:uint[W],in b:uint[W],out z:uint[W]){
    const K = W
    fn greater(a:uint[K], b:uint[K]) -> uint[K] {
        let take_a = a > b
        let chosen:uint[K] = take_a ? a : b
        return chosen
    }
    drive z = greater(a,b)
}";

#[test]
fn fn_and_return_remain_ordinary_identifiers() {
    compile(
        "plain.xdl",
        "module fn(in return:bit,out y:bit){let fn=return drive y=fn}",
        &Default::default(),
    )
    .unwrap();
}

#[cfg(not(feature = "experimental-functions"))]
#[test]
fn syntax_is_opt_in() {
    assert_eq!(syntax::parse(GREATER).unwrap_err().code, "E_SYNTAX");
}

#[cfg(feature = "experimental-functions")]
#[test]
fn declarations_exclude_clocks_storage_instances_and_statements() {
    let f = syntax::parse(GREATER).unwrap().functions.pop().unwrap();
    assert_eq!((f.inputs.len(), f.locals.len(), f.name.at.line), (2, 2, 3));
    for invalid in [
        "fn f(a:clock) -> bit {return 1}",
        "fn f(a:bit) -> reset {return 1}",
        "fn f(a:bit) - > bit {return a}",
        "fn f(a:bit) -> bit {reg s:bit=0 return s}",
        "fn f(a:bit) -> bit {inst u=C(a=a) return u.z}",
        "fn f(a:bit) -> bit {next q=a return a}",
        "fn f(a:bit) -> bit {drive q=a return a}",
        "fn f(a:bit) -> bit {return a return 0}",
        "fn f(a:bit) -> bit {let t = !a}",
        "fn f() -> bit {return 1}",
        "fn f(a:bit,) -> bit {return a}",
        "fn f(a:bit) -> bit {return a} const X=1",
        "let unused=x fn f(a:bit) -> bit {return a}",
    ] {
        let text = format!("module Q(in x:bit,out y:bit){{ {invalid} drive y=x }}");
        assert_eq!(
            syntax::parse(&text).unwrap_err().code,
            "E_SYNTAX",
            "{invalid}"
        );
    }
}

#[cfg(feature = "experimental-functions")]
mod enabled {
    use super::*;
    use std::collections::BTreeMap;
    use xdl::{
        ir::Role,
        project::Project,
        sim::{Interpreter, Values},
    };

    fn reject(text: &str, code: &str, token: &str) {
        let err = compile("rejected.xdl", text, &Default::default()).unwrap_err();
        assert_eq!(err.code, code, "{text}: {err:?}");
        let at = err.at;
        let line = text.lines().nth(at.line - 1).unwrap();
        assert_eq!(
            &line[at.column - 1..at.end_column - 1],
            token,
            "{text}: {err:?}"
        );
    }

    #[test]
    fn lexical_scope_and_type_failures_even_without_a_call() {
        for (body, code, token) in [
            ("fn f(d:bit) -> bit {return x}", "E_NAME", "x"),
            ("fn f(d:bit) -> bit {return q}", "E_NAME", "q"),
            ("fn f(d:bit) -> bit {return u.outp}", "E_NAME", "outp"),
            (
                "fn f(d:bit) -> bit {return g(d)} fn g(t:bit) -> bit {return d}",
                "E_NAME",
                "d",
            ),
            (
                "fn f(d:bit) -> bit {let b=c let c=d return b}",
                "E_NAME",
                "c",
            ),
            ("fn f(d:bit) -> uint[1] {return d}", "E_TYPE", "d"),
            ("fn f(d:bit) -> bit {return 2}", "E_RANGE", "2"),
            ("fn f(d:bit) -> bit {return f(d)}", "E_RECURSION", "f"),
            (
                "fn f(d:bit) -> bit {let t=g(d) return t} fn g(t:bit) -> bit {return f(t)}",
                "E_RECURSION",
                "f",
            ),
            ("fn f(d:bit, d:bit) -> bit {return d}", "E_DUP", "d"),
            ("fn f(d:bit) -> bit {let d=!d return d}", "E_DUP", "d"),
            ("fn f(K:bit) -> bit {return K}", "E_DUP", "K"),
            ("fn f(d:bit) -> bit {let K=d return K}", "E_DUP", "K"),
            (
                "fn f(d:bit) -> bit {return d} fn f(e:bit) -> bit {return e}",
                "E_DUP",
                "f",
            ),
            ("fn shl(t:bit) -> bit {return t}", "E_NAME", "shl"),
            ("fn f(d:bit) -> bit {return z(d)}", "E_CALL", "z"),
            (
                "fn f(d:bit) -> bit {let q:uint[d] = 0 return d}",
                "E_CONST",
                "d",
            ),
            (
                "fn f(d:bit) -> bit {let p:uint[0] = 0 return d}",
                "E_RANGE",
                "0",
            ),
        ] {
            reject(
                &format!("module M(in x:bit,out y:bit){{ const K = 3 {body} let q=x drive y=q }}"),
                code,
                token,
            );
        }
    }

    #[test]
    fn arguments_are_typed_at_the_call_even_when_unused() {
        for (call, code, token) in [
            ("greater(a)", "E_CALL", "greater"),
            ("greater(a,b,b)", "E_CALL", "greater"),
            ("greater(a,16)", "E_RANGE", "16"),
            ("greater(a,bit_at(b,1))", "E_TYPE", "bit_at"),
            ("greater(a,slice(b,2,0))", "E_TYPE", "slice"),
            ("slice(a,greater(a,b),0)", "E_CONST", "greater"),
        ] {
            reject(&GREATER.replace("greater(a,b)", call), code, token);
        }
        let ignore = "module Ignore(in clk:clock,in rst:bit,out q:bit) {
            fn fixed(v:bit) -> bit { return 1 }
            sync rising(clk) reset high(rst) { drive q=fixed(clk) }
        }";
        reject(ignore, "E_CLOCK", "clk");
        reject(
            &ignore.replace("fixed(clk)", "fixed(rst)"),
            "E_RESET",
            "rst",
        );
    }

    #[test]
    fn same_function_in_two_domains_is_local_to_each_call() {
        let text = "module Duo(in c:clock,in d:clock,in x:bit @a,in y:bit @b,
                out q:bit @a,out r:bit @b) {
            fn pick(v:bit, spare:bit) -> bit { return !v }
            domain a=rising(c) reset none
            domain b=falling(d) reset none
            sync a { drive q=pick(x,x) }
            sync b { drive r=pick(y,y) }
        }";
        let design = compile("duo.xdl", text, &Default::default()).unwrap();
        for domain in ["a", "b"] {
            assert_eq!(
                design
                    .signals
                    .iter()
                    .filter(|s| matches!(s.role, Role::Let { .. })
                        && s.domain.as_deref() == Some(domain))
                    .count(),
                3
            );
        }
        reject(&text.replace("pick(y,y)", "pick(y,x)"), "E_CDC", "x");
    }

    #[test]
    fn specializations_have_exact_widths_and_no_hidden_state() {
        let nested = GREATER.replace("a > b", "larger(a,b)").replace(
            "drive z",
            "fn larger(a:uint[W], b:uint[W]) -> bit { return a > b } drive z",
        );
        for w in 1..=5u32 {
            let params = BTreeMap::from([("W".into(), w.into())]);
            let d = compile("max.xdl", &nested, &params).unwrap();
            assert!(d
                .signals
                .iter()
                .all(|s| matches!(s.role, Role::Input | Role::Output { .. } | Role::Let { .. })));
            let mut sim = Interpreter::new(&d).unwrap();
            for a in 0..(1u32 << w) {
                for b in 0..(1u32 << w) {
                    let sample = sim
                        .step(&Values::from([
                            ("a".into(), a.into()),
                            ("b".into(), b.into()),
                        ]))
                        .unwrap();
                    assert_eq!(sample.after["z"], a.max(b).into());
                }
            }
        }
        let d = compile(
            "unused.xdl",
            &GREATER.replace("greater(a,b)", "a"),
            &Default::default(),
        )
        .unwrap();
        assert_eq!((d.signals.len(), d.nodes.len()), (3, 1));
    }

    #[test]
    fn repeated_calls_cannot_create_unbounded_graphs() {
        let mut fns = String::from("fn f0(v:bit) -> bit {return v}");
        for i in 1..=32 {
            let prev = i - 1;
            fns.push_str(&format!(
                " fn f{i}(v:bit) -> bit {{return f{prev}(v) ^ f{prev}(v)}}"
            ));
        }
        let text = format!("module P(in x:bit,out y:bit){{ {fns} drive y=x }}");
        let error = compile("huge.xdl", &text, &Default::default()).unwrap_err();
        assert_eq!(error.code, "E_LIMIT");
        assert!(error.message.contains("function expansion"));
    }

    #[test]
    fn incremental_edits_rebuild_and_recover_with_exact_maps() {
        let mut project = Project::default();
        let build = |p: &mut Project, text: &str| {
            p.build(
                &BTreeMap::from([("max.xdl".into(), text.into())]),
                "max.xdl",
                &Default::default(),
            )
        };
        let changed = GREATER.replace("a > b", "a < b");
        let first = build(&mut project, GREATER).unwrap().netmap(true).unwrap();
        assert!(build(&mut project, &GREATER.replace("a > b", "a < c")).is_err());
        assert_ne!(
            build(&mut project, &changed).unwrap().netmap(true).unwrap(),
            first
        );
        assert_eq!(
            build(&mut project, GREATER).unwrap().netmap(true).unwrap(),
            first
        );
        assert_eq!(
            build(&mut Project::default(), GREATER)
                .unwrap()
                .netmap(true)
                .unwrap(),
            first
        );
    }
}
