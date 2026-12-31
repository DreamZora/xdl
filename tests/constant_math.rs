//! Parameter arithmetic must disappear before any simulation or hardware lowering.
use num_bigint::BigUint;
use xumi::{compile, ir::Op, sim::Interpreter, syntax};

fn check(text: &str) -> xumi::ir::Design {
    compile("arithmetic.xum", text, &Default::default()).unwrap()
}

fn reject(text: &str, code: &str, token: &str) {
    let error = compile("arithmetic.xum", text, &Default::default()).unwrap_err();
    assert_eq!(error.code, code, "{text}: {error:?}");
    let at = error.at;
    let line = text.lines().nth(at.line - 1).unwrap();
    assert_eq!(&line[at.column - 1..at.end_column - 1], token, "{error:?}");
}

#[test]
fn round_only_when_requested_and_never_emit_a_divider() {
    for a in 0u32..32 {
        for b in 1u32..=16 {
            let text = format!(
                "module Ratio(out lo:uint[6],out hi:uint[6]) {{
                drive lo=$floor_div({a},{b}) drive hi=$ceil_div({a},{b}) }}"
            );
            let design = check(&text);
            assert_eq!(design.nodes.len(), 2);
            assert!(design
                .nodes
                .iter()
                .all(|node| matches!(node.op, Op::Const(_))));
            let out = Interpreter::new(&design)
                .unwrap()
                .step(&Default::default())
                .unwrap()
                .after;
            assert_eq!(out["lo"], (a / b).into());
            assert_eq!(out["hi"], a.div_ceil(b).into());

            let exact = format!("module Ratio(out q:uint[6]) {{drive q = {a} / {b}}}");
            if a % b == 0 {
                let design = check(&exact);
                assert_eq!(design.nodes.len(), 1);
                assert!(matches!(&design.nodes[0].op, Op::Const(n) if n == &out["lo"]));
            } else {
                reject(&exact, "E_DIV", "/");
            }
        }
    }
}

#[test]
fn arbitrary_precision_precedence_and_constraint_text() {
    let huge = BigUint::from(1u8) << 130usize;
    let design = check(&format!(
        "module Large[N:pos={huge}, W:pos=$bits(N - 1)]
        (out a:uint[W],out b:uint[W + 1],out c:uint[W])
        where N / (2 * 4) == N / 8 {{
        const D = 24/3/2*4+1 // (24/3)/2 * 4 + 1
        drive a = N / 2 + D
        drive b = $ceil_div(N * N + 1, N)
        drive c = $floor_div(N * N - 1, N)
    }}"
    ));
    let out = Interpreter::new(&design)
        .unwrap()
        .step(&Default::default())
        .unwrap()
        .after;
    assert_eq!(design.parameters["W"], 130u32.into());
    assert_eq!(out["a"], (&huge >> 1usize) + 17u32);
    assert_eq!(out["b"], &huge + 1u32);
    assert_eq!(out["c"], &huge - 1u32);
    let m = syntax::parse("module T[N:pos=4](out y:bit) where N / (1+1) == 2 {drive y=0}").unwrap();
    assert_eq!(m.constraints[0].to_string(), "N / (1 + 1) == 2");
}

#[test]
fn ordinary_names_do_not_capture_dollar_calls() {
    let design = check(
        "module bits[exact_div:pos=9](
        in floor_div:bit, in ceil_div:bit, out bits:uint[$bits(exact_div)]) {
        drive bits = floor_div ? bits(7) : exact_div(12, 2)
    }",
    );
    assert_eq!(design.parameters["exact_div"], 9u32.into());
    for (expr, code, token) in [
        ("$bits(1, 2)", "E_CALL", "$bits"),
        ("$floor_div(7)", "E_CALL", "$floor_div"),
        ("$ceil_div(1,0)", "E_DIV", "$ceil_div"),
        ("$floor_div(0,0)", "E_DIV", "$floor_div"),
        ("1 / 0", "E_DIV", "/"),
        ("5 / 2 * 2", "E_DIV", "/"),
        ("1 / (2 - 3)", "E_CONST", "-"),
        ("x / 2", "E_CONST", "x"),
        ("1 / x", "E_CONST", "x"),
        ("$bits(x)", "E_CONST", "x"),
        ("$floor_div(x,2)", "E_CONST", "x"),
        ("$ceil_div(7,x)", "E_CONST", "x"),
        ("floor_div(5,2)", "E_CALL", "floor_div"),
        ("ceil_div(5,2)", "E_CALL", "ceil_div"),
        ("$indexed(1)", "E_CALL", "$indexed"),
        ("$ bits(1)", "E_CALL", "$"),
        ("$missing(1)", "E_CALL", "$missing"),
        ("$bits", "E_SYNTAX", "$bits"),
    ] {
        reject(
            &format!("module T(in x:uint[4],out y:uint[4]) {{drive y={expr}}}"),
            code,
            token,
        );
    }
    reject("module T(in $bits:bit) {}", "E_NAME", "$bits");
    reject(
        "module T[outside:pos=1](out q:bit) @verified(outside==4/2) {drive q=0}",
        "E_VERIFIED",
        "/",
    );
}

#[cfg(feature = "pure-functions")]
#[test]
fn local_calls_win_even_in_forward_references_but_are_not_constant_functions() {
    for name in ["bits", "exact_div", "floor_div", "ceil_div"] {
        let source = format!(
            "module T[W:pos=$bits(0)](in x:bit,out q:bit) {{
            fn forward(v:bit) -> bit {{ return {name}(v) }}
            fn {name}(v:bit) -> bit {{ return !v }}
            drive q=forward(x) }}"
        );
        let design = check(&source);
        assert_eq!(design.parameters["W"], 1u32.into());
        let mut sim = Interpreter::new(&design).unwrap();
        for value in 0..=1u32 {
            assert_eq!(
                sim.step(&[("x".into(), value.into())].into())
                    .unwrap()
                    .after["q"],
                (1 - value).into()
            );
        }
        let call = if name == "bits" {
            "bits(5)".into()
        } else {
            format!("{name}(5,2)")
        };
        reject(&source.replace("$bits(0)", &call), "E_CONST", name);
    }
}

#[cfg(feature = "named-data")]
#[test]
fn a_record_called_bits_does_not_conflict_with_width_calculation() {
    let text = "module T(in x:uint[3],out q:uint[3]) {
        struct bits { data:uint[$bits(4)] }
        let rec = bits(data=x)
        drive q=rec.data
    }";
    check(text);
    reject(&text.replace("$bits(4)", "bits(4)"), "E_CONST", "bits");
}

#[cfg(feature = "static-generate")]
#[test]
fn only_selected_bounds_are_evaluated() {
    let source = "module T[N:pos=3](in x:uint[N],out q:bit) {
        for i in $ceil_div(N, 2) {
            if i == 0 { let lane[i] = bit_at(x, $floor_div(N,2)) }
            else { let lane[i] = lane[(i - 1) / 2] }
        }
        if 6 / N == 2 { let result = lane[2 / 2] }
        else { let result = bit_at(x, 1 / 0) }
        drive q = result
    }";
    check(source);
    reject(&source.replace("== 2", "== 3"), "E_DIV", "/");
}
