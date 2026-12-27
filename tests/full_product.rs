use xdl::compile;

#[test]
fn products_do_not_reserve_identifiers_or_redefine_static_math() {
    let p = "module P(in umul:uint[2*4],out smul:uint[8]) { drive smul=umul }";
    compile("ok.xdl", p, &Default::default()).unwrap();
    let bad = "module P(in a:uint[8],out q:uint[16]) { drive q=a*a }";
    assert_eq!(
        compile("bad.xdl", bad, &Default::default())
            .unwrap_err()
            .code,
        "E_CONST"
    );
}

#[cfg(not(feature = "experimental-product"))]
#[test]
fn legacy_rejects_product_functions() {
    for op in ["umul", "smul"] {
        let text = format!("module P(in a:uint[3],out y:uint[6]) {{ drive y={op}(a,a) }}");
        assert_eq!(
            compile("x", &text, &Default::default()).unwrap_err().code,
            "E_CALL"
        );
    }
}

#[cfg(feature = "experimental-product")]
#[test]
fn reject_unsized_or_non_word_inputs_and_output_truncation() {
    for (expr, code, token) in [
        ("smul(a,1)", "E_TYPE", "1"),
        ("umul(3,b)", "E_TYPE", "3"),
        ("smul(flag,b)", "E_TYPE", "flag"),
        ("umul(a,flag)", "E_TYPE", "flag"),
        ("smul(a,a)", "E_TYPE", "smul"),
        ("umul(a)", "E_CALL", "umul"),
        ("smul(a,b,a)", "E_CALL", "smul"),
        ("slice(b,umul(a,b),0)", "E_CONST", "umul"),
    ] {
        let text = format!(
            "module P(in a:uint[3],in b:uint[5],in flag:bit,out y:uint[8]) {{ drive y={expr} }}"
        );
        let e = compile("bad", &text, &Default::default()).unwrap_err();
        assert_eq!(e.code, code, "{e:?}");
        assert_eq!(&text[e.at.column - 1..e.at.end_column - 1], token, "{e:?}");
    }
    let big = format!(
        "module P(in a:uint[{}],out y:uint[1]) {{ drive y=umul(a,a) }}",
        usize::MAX
    );
    assert_eq!(
        compile("range", &big, &Default::default())
            .unwrap_err()
            .code,
        "E_RANGE"
    );
}
#[cfg(feature = "experimental-product")]
#[test]
fn unequal_inputs_nested_and_unsigned_result() {
    use xdl::sim::{Interpreter, Values};
    let text =
        "module P(in a:uint[3],in b:uint[5],out s:uint[8],out u:uint[8],out r:bit,out y:uint[11]) {
        drive s=smul(a,b)
        drive u=umul(a,b)
        drive r=smul(a,b)<smul(a,b +% 1)
        drive y=umul(smul(a,b),a)
    }";
    let d = compile("p.xdl", text, &Default::default()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for a in 0u32..8 {
        for b in 0u32..32 {
            let p = |x: u32| ((((a as i32 ^ 4) - 4) * ((x as i32 ^ 16) - 16)) & 255) as u32;
            let frame = sim
                .step(&Values::from([
                    ("a".into(), a.into()),
                    ("b".into(), b.into()),
                ]))
                .unwrap();
            let y = frame.after;
            for (name, val) in [
                ("u", a * b),
                ("s", p(b)),
                ("r", u32::from(p(b) < p((b + 1) % 32))),
                ("y", p(b) * a),
            ] {
                assert_eq!(y[name], val.into(), "{a} {b} {name}");
            }
        }
    }
    for target in ["sv", "v", "rtlil", "gates"] {
        let rtl = xdl::rtl::emit(&d, target, true).unwrap();
        assert!(rtl.contains("p.xdl"));
        assert_eq!(
            rtl.matches("cell $mul ").count(),
            if target == "rtlil" { 6 } else { 0 }
        );
    }
}
