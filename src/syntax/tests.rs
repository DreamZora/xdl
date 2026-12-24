use super::*;

#[test]
fn stage5_examples_keep_locations_and_domains() {
    let adder = parse(include_str!("../../examples/adder/next.xdl")).unwrap();
    assert!(!adder.named && adder.domains.is_empty());
    assert_eq!(
        adder.params[0].0.at,
        Span {
            line: 1,
            column: 14,
            end_column: 15
        }
    );
    let wide = &adder.blocks[0].lets[0].1;
    assert!(matches!(&wide.kind, ExprKind::Binary(op, ..) if op == "+&"));
    assert_eq!(
        wide.at,
        Span {
            line: 5,
            column: 18,
            end_column: 20
        }
    );

    let blink = parse(include_str!("../../examples/blink/next.xdl")).unwrap();
    assert!(matches!(&blink.params[0].1.kind, ExprKind::Number(n) if n == "50000000"));
    assert_eq!(blink.domains[0].name.text, "default");
    assert_eq!(blink.blocks[0].domain.as_ref().unwrap().text, "default");
    assert_eq!(blink.blocks[0].end.line, 14);
    assert_eq!(blink.end.line, 15);

    let fifo = parse(include_str!("../../examples/fifo2/next.xdl")).unwrap();
    let block = &fifo.blocks[0];
    assert_eq!(
        (block.regs.len(), block.next.len(), block.drives.len()),
        (4, 4, 3)
    );

    let bridge = parse(include_str!("../../examples/clocks/level.xdl")).unwrap();
    assert!(bridge.named);
    let dst = &bridge.domains[1];
    assert_eq!(dst.edge.text, "falling");
    let reset = dst.reset.as_ref().unwrap();
    assert_eq!(reset.mode, ResetMode::AsyncSync);
    assert!(!reset.active_high);
    let (sample, source) = &bridge.blocks[1].levels[0];
    assert_eq!(
        (sample.text.as_str(), source.text.as_str()),
        ("sampled", "held")
    );
    assert_eq!(source.at.line, 16);
}

#[test]
fn line_comments_and_columns_count_characters() {
    let src = "// 注释 @period(3ns)\r\n\u{3000}module M(out q: bit){drive q=1} // eof";
    let module = parse(src).unwrap();
    assert_eq!(
        module.name.at,
        Span {
            line: 2,
            column: 9,
            end_column: 10
        }
    );
    let diagnostics = parse("module M(out q: bit){drive q=1\n//尾").unwrap_err();
    assert_eq!(
        diagnostics.at,
        Span {
            line: 2,
            column: 4,
            end_column: 4
        }
    );
}

#[test]
fn precedence_and_associativity() {
    fn repr(expr: &Expr) -> String {
        match &expr.kind {
            ExprKind::Number(s) | ExprKind::Ref(s) => s.clone(),
            ExprKind::Binary(op, l, r) => format!("({} {op} {})", repr(l), repr(r)),
            ExprKind::Not(v) => format!("!{}", repr(v)),
            ExprKind::Mux(c, t, f) => format!("({} ? {} : {})", repr(c), repr(t), repr(f)),
            ExprKind::Call(_, _) => panic!(),
        }
    }
    let module =
        parse("module M(out q: bit){drive q = !a | b ^ c & d == e + f * g - h ? i : j ? k : l}")
            .unwrap();
    assert_eq!(
        repr(&module.blocks[0].drives[0].1),
        "((!a | (b ^ (c & (d == ((e + (f * g)) - h))))) ? i : (j ? k : l))"
    );
}

#[test]
fn rejects_invalid_numbers_names_trailing_input_and_malformed_blocks() {
    for bad in ["1__2", "13_", "2foo"] {
        let error = parse(&format!("module M(out q: bit){{drive q={bad}}}")).unwrap_err();
        assert_eq!(error.code, "E_SYNTAX");
        assert!(error.message.contains(bad));
    }
    for (src, code) in [
        ("", "E_SYNTAX"),
        ("module M(out reg: bit){}", "E_NAME"),
        ("module M(out q: bit){} x", "E_SYNTAX"),
        ("module M(out q: bit){drive q= (x}", "E_SYNTAX"),
        ("module M(out q: bit){drive q= x ? 1}", "E_SYNTAX"),
        ("module M(out q: bit){reg r: bit = 0 drive q=r}", "E_CLOCK"),
        (
            "module M(in c: clock){sync high(c) reset high(r) {}}",
            "E_CLOCK",
        ),
    ] {
        assert_eq!(parse(src).unwrap_err().code, code, "{src}");
    }
}

#[test]
fn bounded_recursion_and_ast_drop() {
    for expr in [
        "(".repeat(10_000),
        "!".repeat(10_000),
        "a?".repeat(10_000),
        "a+".repeat(10_000),
        "(".repeat(70) + &"a+(".repeat(20) + &"a+".repeat(100),
    ] {
        let input = format!("module M(out q: bit){{drive q={expr}a}}");
        assert_eq!(parse(&input).unwrap_err().code, "E_LIMIT");
    }
}
