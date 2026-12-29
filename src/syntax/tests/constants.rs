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

#[test]
fn packed_width_preserves_types_and_rejects_values() {
    let src = "module T[const W=$packed_width(uint[$uint_bits(7)])](
        out q:uint[W]) {drive q=$packed_width(bit)}";
    let m = parse(src).unwrap();
    let query = &m.derived[0].1;
    assert_eq!(
        &src[query.at.column - 1..query.at.end_column - 1],
        "$packed_width"
    );
    let ExprKind::PackedWidth(ty) = &query.kind else {
        panic!()
    };
    let Type::Uint(expr) = &**ty else { panic!() };
    assert!(matches!(&expr.kind, ExprKind::Call(name, _) if name == "$uint_bits"));
    let ExprKind::PackedWidth(ty) = &m.blocks[0].drives[0].1.kind else {
        panic!()
    };
    assert!(matches!(**ty, Type::Bit));
    for wrong in ["value", "clock", "reset", "3"] {
        let text = format!("module T(in value:bit){{const W=$packed_width({wrong})}}");
        let err = parse(&text).unwrap_err();
        assert_eq!(err.code, "E_TYPE");
        assert_eq!(&text[err.at.column - 1..err.at.end_column - 1], wrong);
    }
}

#[cfg(feature = "named-data")]
#[test]
fn packed_width_can_refer_to_later_data_declarations() {
    let src = "module T(out q:uint[$packed_width(Record)]) {
        enum Mode { Read, Write }
        struct Record { payload:uint[8], tag:Mode }
        drive q=$packed_width(Mode)
    }";
    let m = parse(src).unwrap();
    let Type::Uint(width) = &m.ports[0].ty else {
        panic!()
    };
    let ExprKind::PackedWidth(ty) = &width.kind else {
        panic!()
    };
    assert!(matches!(&**ty,Type::Named(name) if name.text == "Record"));
}

#[test]
fn packed_width_bounds_recursion_and_tree_height() {
    let query = |n| {
        format!(
            "$packed_width(uint[{}1{}])",
            "$packed_width(uint[".repeat(n),
            "])".repeat(n)
        )
    };
    let design = |expr: String| format!("module T(out q:bit) {{drive q={expr}}}");
    parse(&design(query(95))).unwrap();
    for expr in [query(96), query(1024), query(95) + "+1"] {
        assert_eq!(parse(&design(expr)).unwrap_err().code, "E_LIMIT");
    }
}
