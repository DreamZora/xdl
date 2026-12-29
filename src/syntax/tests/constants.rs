//! Keep compile-time declarations disjoint from public parameters and hardware.
use super::*;

#[test]
fn derived_values_follow_parameters_and_keep_source_spans() {
    let src = "module T[A:pos=12, const N=A/4, const W=$uint_bits(N)](out q:uint[W]) {drive q=N}";
    let m = parse(src).unwrap();
    assert_eq!(m.params.len(), 1);
    assert_eq!(m.params[0].0.text, "A");
    assert_eq!(m.derived.len(), 2);
    for ((name, expression), (key, op)) in m.derived.iter().zip([("N", "/"), ("W", "$uint_bits")]) {
        assert_eq!(name.text, key);
        let at = expression.at;
        assert_eq!(&src[at.column - 1..at.end_column - 1], op);
    }
    assert!(m.constants.is_empty());
    let private = parse("module T[const Z=0](out q:bit){drive q=Z}").unwrap();
    assert!(private.params.is_empty());
    assert_eq!(private.derived[0].0.text, "Z");
    let error = parse("module T[const Z=0,W:pos=2](out q:bit){}").unwrap_err();
    assert_eq!(error.code, "E_SYNTAX");
    assert_eq!(error.at.column, 20);
}

#[test]
fn constant_functions_are_contextual_and_separate_from_body_constants() {
    let text = "module T[N:pos=13,const W=bytes(N,8)](out q:uint[W]) {
        const fn = 1
        const fn bytes(n:nat,size:pos) -> nat {
            let groups = $ceil_div(n,size)
            return groups * size
        }
        const type = fn
        const fn choose(nat:bool,ct:nat) -> pos {return nat ? ct : 1}
        drive q=0
    }";
    let m = parse(text).unwrap();
    assert_eq!(m.constants.len(), 2);
    assert_eq!(m.constants[0].0.text, "fn");
    assert_eq!(m.constants[1].0.text, "type");
    let [bytes, choose] = &m.const_functions[..] else {
        panic!()
    };
    assert_eq!(bytes.name.text, "bytes");
    assert_eq!(bytes.inputs[0].1, ConstType::Nat);
    assert_eq!(bytes.inputs[1].1, ConstType::Pos);
    assert_eq!(bytes.output, ConstType::Nat);
    assert_eq!(bytes.locals[0].0.text, "groups");
    assert_eq!(choose.inputs[0].1, ConstType::Bool);
    assert_eq!(choose.output, ConstType::Pos);
    assert!(matches!(choose.result.kind, ExprKind::Mux(..)));
    for (i, _) in text.char_indices() {
        assert!(parse(&text[..i]).is_err(), "{i}");
    }
}

#[test]
fn reject_hardware_types_and_incomplete_function_declarations() {
    for decl in [
        "f() -> nat {return 1}",
        "f(a:uint[3]) -> nat {return a}",
        "f(a:nat) - > nat {return a}",
        "f(a:nat) -> bit {return a}",
        "f(a:nat) -> nat {let v:nat = a return v}",
        "f(a:pos) -> bool {let v=a==0}",
    ] {
        let text = format!("module T(out q:bit) {{const fn {decl} drive q=0}}");
        assert_eq!(parse(&text).unwrap_err().code, "E_SYNTAX", "{decl}");
    }
}

#[cfg(feature = "static-generate")]
#[test]
fn static_guards_only_admit_comparisons_and_boolean_constant_calls() {
    let text = "module T(out q:bit) {
        const fn enabled(a:nat) -> bool {return a > 0}
        if enabled(4) {let result:bit = 1}
        drive q=result
    }";
    parse(text).unwrap();
    for bad in [
        text.replace("bool", "nat"),
        text.replace("enabled(4)", "other(4)"),
    ] {
        assert_eq!(parse(&bad).unwrap_err().code, "E_CONST");
    }
}
