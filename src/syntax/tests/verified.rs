use super::*;

#[test]
fn metadata_preserves_alternatives_and_source_positions_after_hard_constraints() {
    let source = "module Foo[W:pos=9, N:pos=8](out q:bit)
where N < W where W <= N*2
@verified(W == 9, N == 8)
@verified(W == 1_3, N == 8)
{ drive q=1 }";
    let m = parse_standalone(source).unwrap();
    assert_eq!(m.constraints.len(), 2);
    assert_eq!(m.verified.len(), 2);
    for (group, expected) in m
        .verified
        .iter()
        .zip([["W == 9", "N == 8"], ["W == 13", "N == 8"]])
    {
        assert_eq!(
            group.iter().map(ToString::to_string).collect::<Vec<_>>(),
            expected
        );
    }
    let expr = &m.verified[1][0];
    let ExprKind::Binary(op, left, right) = &expr.kind else {
        panic!("expected comparison");
    };
    assert_eq!(op, "==");
    assert!(matches!(&left.kind, ExprKind::Ref(s) if s == "W"));
    assert!(matches!(&right.kind, ExprKind::Number(s) if s == "13"));
    for (at, token) in [(left.at, "W"), (expr.at, "=="), (right.at, "1_3")] {
        assert_eq!(at.line, 4);
        let line = source.lines().nth(at.line - 1).unwrap();
        assert_eq!(&line[at.column - 1..at.end_column - 1], token);
    }
}

#[test]
fn verified_is_contextual_and_needs_no_where_clause() {
    let m = parse(
        "module verified(in verified:bit, out q:bit) {
        // @verified(ignored == 0)
        drive q=verified
    }",
    )
    .unwrap();
    assert!(m.verified.is_empty());
    assert_eq!(m.name.text, "verified");
    let m = parse(
        "module M[W:pos=2](in c:clock @period(10ns), out q:bit @verified)
        @verified(W > 0, W <= 4) {
            domain verified = rising(c) reset none
            sync verified { drive q=1 }
        }",
    )
    .unwrap();
    assert!(m.constraints.is_empty());
    assert_eq!(m.timing.len(), 1);
    assert_eq!(m.ports[1].domain.as_ref().unwrap().text, "verified");
    assert_eq!(m.verified[0].len(), 2);
    for op in ["==", "!=", "<", "<=", ">", ">="] {
        let m = parse(&format!(
            "module M[verified:pos=2](out q:bit) @verified(verified {op} 0) {{ drive q=1 }}"
        ))
        .unwrap();
        assert_eq!(m.verified[0][0].to_string(), format!("verified {op} 0"));
    }
}

#[test]
fn reject_empty_groups_and_computations_at_the_first_invalid_token() {
    for (tail, bad) in [
        ("()", ")"),
        ("(,)", ","),
        ("(W == 9,)", ")"),
        ("(W == 1,, N == 2)", ","),
        ("(W)", ")"),
        ("(W = 8)", "="),
        ("(W < 2 < 4)", "<"),
        ("(W == N)", "N"),
        ("(N == 0_)", "0_"),
        ("(W == -1)", "-"),
        ("(9 == W)", "9"),
        ("(W == 1 + 2)", "+"),
        ("(W-1 == 2)", "-"),
        ("(W == exact_div(N,2))", "exact_div"),
        ("(f(W) == 1)", "("),
        ("(obj.W == 2)", "."),
        ("(W[0] == 1)", "["),
        ("(where == 1)", "where"),
        ("(W == 1 N == 2)", "N"),
        ("(W == 2) @verified()", ")"),
        ("", "{"),
        ("(W == 2", "{"),
    ] {
        let src = format!("module M[W:pos=2](out q:bit)\n@verified{tail} {{drive q=1}}");
        let err = parse(&src).unwrap_err();
        assert_eq!((err.code, err.at.line), ("E_VERIFIED", 2), "{tail}");
        let line = src.lines().nth(1).unwrap();
        assert_eq!(
            &line[err.at.column - 1..err.at.end_column - 1],
            bad,
            "{tail}"
        );
    }
    for tail in [
        "@",
        "@verified",
        "@verified(",
        "@verified(W",
        "@verified(W ==",
    ] {
        let src = format!("module M[W:pos=2](out q:bit) where W > 0 {tail}");
        assert!(parse(&src).is_err());
        // The source index only parses imports and module names.
        assert_eq!(module_name(&src).unwrap().text, "M");
    }
}

#[test]
fn metadata_cannot_split_or_replace_a_hard_constraint() {
    for clause in [
        "where W == @verified(W == 2)",
        "where @verified(W == 2)",
        "@verified(W == 2) where W > 0",
        "where W > 0 @verified(W == 2) where W < 9",
        "@period(10ns)",
    ] {
        assert!(
            parse(&format!(
                "module M[W:pos=2](out q:bit) {clause} {{drive q=1}}"
            ))
            .is_err(),
            "{clause}"
        );
    }
}
