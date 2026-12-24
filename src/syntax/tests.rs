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
    let Binding::Let(_, wide) = &adder.blocks[0].bindings[0] else {
        panic!("expected the wide sum");
    };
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

#[test]
fn timing_words_are_contextual_and_annotations_are_distinct() {
    let source = "module timing(in clk:clock @period(2_000.0_5ps), in data:bit @period,
        in pin:bit @async, out q:bit @timing) {
        const hz = 1
        timing clock clk = hz(hz)
        // timing clock clk = 100MHz
        domain period = rising(clk) reset none
        domain timing = falling(clk) reset none
        sync period { reg sample:bit next sample=data }
        sync timing { sync_level shared=sample drive q=shared }
    }";
    let m = parse(source).unwrap();
    let names: Vec<_> = m
        .ports
        .iter()
        .map(|p| p.domain.as_ref().map(|n| n.text.as_str()))
        .collect();
    assert_eq!(names, [None, Some("period"), Some("async"), Some("timing")]);
    let [Timing::Clock {
        at,
        spec: ClockSpec::Period {
            value,
            waveform: None,
        },
        attribute: true,
        ..
    }, Timing::Clock {
        at: decl,
        spec: ClockSpec::Hertz(arg),
        attribute: false,
        ..
    }] = &m.timing[..]
    else {
        panic!("unexpected timing syntax: {:?}", m.timing);
    };
    assert_eq!((at.line, at.column), (1, 28));
    assert_eq!((decl.line, decl.column), (4, 16));
    assert_eq!((&*value.value, &*value.unit), ("2000.05", "ps"));
    assert_eq!(arg.text, "hz");
    let plain = parse("module M(in timing:bit, out period:bit){ drive period=timing }").unwrap();
    assert!(plain.timing.is_empty());
}

#[test]
fn timing_blocks_and_files_share_entries() {
    let body = "{
        clock c = 0.125GHz
        clock c = hz(125_000_000)
        clock c = period(8ns, rise=0ps, fall=4000ps)
        require hz(CLK_HZ) == frequency(c)
    }";
    let (name, file) = parse_timing(&format!("timing for Blink {body} // @period(10ns)")).unwrap();
    assert_eq!(name.text, "Blink");
    let m = parse(&format!("module Blink(in c:clock){{ timing {body} }}")).unwrap();
    for entries in [m.timing, file] {
        let [Timing::Clock {
            spec: ClockSpec::Frequency(freq),
            ..
        }, Timing::Clock {
            spec: ClockSpec::Hertz(hz),
            ..
        }, Timing::Clock {
            spec:
                ClockSpec::Period {
                    value,
                    waveform: Some((rise, fall)),
                },
            ..
        }, Timing::Require {
            at,
            hz: expected,
            port,
        }] = &entries[..]
        else {
            panic!("unexpected timing syntax: {entries:?}");
        };
        assert_eq!((&*freq.value, &*freq.unit), ("0.125", "GHz"));
        assert_eq!(hz.text, "125000000");
        assert_eq!(
            (&*value.value, &*rise.value, &*fall.value),
            ("8", "0", "4000")
        );
        assert_eq!((&*expected.text, &*port.text, at.line), ("CLK_HZ", "c", 5));
    }
}

#[test]
fn units_and_decimal_points_never_enter_hardware_expressions() {
    for literal in ["1.1", "3MHz", "1_2ps", "0.01ns"] {
        let error = parse(&format!("module M(out q:bit){{drive q={literal}}}")).unwrap_err();
        assert_eq!(error.code, "E_SYNTAX");
        assert!(error.message.contains(literal));
    }
    for (mark, code) in [
        ("@period", "E_TIMING_ATTRIBUTE"),
        ("@period()", "E_TIMING_ATTRIBUTE"),
        ("@peroid(20ns)", "E_TIMING_ATTRIBUTE"),
        ("@period(-1ps)", "E_TIMING_VALUE"),
        ("@period(20)", "E_TIMING_UNIT"),
        ("@period(1_.0ps)", "E_TIMING_VALUE"),
        ("@period(1._0ps)", "E_TIMING_VALUE"),
        ("@period(0.1.0ns)", "E_TIMING_VALUE"),
        ("@period(1e3ns)", "E_TIMING_UNIT"),
    ] {
        let error = parse(&format!("module M(in c:clock {mark}){{}}")).unwrap_err();
        assert_eq!(error.code, code, "{mark}");
    }
}

#[test]
fn invalid_or_unsupported_timing_is_not_skipped() {
    for (body, code) in [
        ("{}", "E_TIMING_SYNTAX"),
        ("{ clock c = hz(1.5) }", "E_TIMING_VALUE"),
        ("{ clock c = hz(12MHz) }", "E_TIMING_VALUE"),
        ("{ clock c = period(10ns,rise=2ns) }", "E_TIMING_SYNTAX"),
        ("{ clock c = 1MHz input d }", "E_TIMING_UNSUPPORTED"),
        ("{ require hz(F) = frequency(c) }", "E_TIMING_SYNTAX"),
        ("{ clock c = 1ns", "E_TIMING_SYNTAX"),
        ("{ clock c = 1ns } trailing", "E_TIMING_SYNTAX"),
    ] {
        assert_eq!(
            parse_timing(&format!("timing for M {body}"))
                .unwrap_err()
                .code,
            code,
            "{body}"
        );
    }
}

#[test]
fn project_index_reads_only_the_declaration_name() {
    let source = "// module Wrong\nmodule // a library\n  Real(in x:bit){???";
    let name = module_name(source).unwrap();
    assert_eq!(name.text, "Real");
    assert_eq!((name.at.line, name.at.column), (3, 3));
    assert!(parse(source).is_err());
    for bad in ["", "// missing", "let x = y", "module", "module inst()"] {
        let header = module_name(bad).unwrap_err();
        let full = parse(bad).unwrap_err();
        assert_eq!((header.code, header.at), (full.code, full.at));
    }
}

#[test]
fn pair_and_lane_keep_calls_and_constraints() {
    let pair = parse(include_str!("../../examples/hierarchy/Pair.xdl")).unwrap();
    let [Binding::Instance(narrow), Binding::Instance(wide)] = &pair.blocks[0].bindings[..] else {
        panic!("missing Pair instances");
    };
    assert_eq!((&*narrow.name.text, &*wide.name.text), ("narrow", "wide"));
    assert_eq!(wide.module.text, "Lane");
    assert_eq!(wide.name.at.line, 8);
    assert!(matches!(&wide.params[0].1.kind, ExprKind::Binary(op, ..) if op == "*"));
    let pins: Vec<_> = wide.inputs.iter().map(|(n, _)| n.text.as_str()).collect();
    assert_eq!(pins, ["run", "rst", "clk"]);
    let lane = parse(include_str!("../../examples/hierarchy/Lane.xdl")).unwrap();
    assert_eq!(lane.constraints.len(), 1);
    assert_eq!(
        (lane.constraints[0].at.line, lane.constraints[0].at.column),
        (3, 3)
    );
    assert!(matches!(&lane.constraints[0].kind, ExprKind::Binary(op, ..) if op == "<="));
}

#[test]
fn interleaved_bindings_and_multiline_output_references() {
    let m = parse(
        "module Top(out q:bit){
        inst a = Source()
        let z = a // select its output
          . pin
        inst b = Gate(x=z, y=!a.pin,)
        drive q = b.pin
    }",
    )
    .unwrap();
    let [Binding::Instance(a), Binding::Let(_, z), Binding::Instance(b)] =
        &m.blocks[0].bindings[..]
    else {
        panic!("expected inst, let, inst");
    };
    assert!(a.params.is_empty() && a.inputs.is_empty());
    assert!(matches!(&z.kind, ExprKind::Ref(name) if name == "a.pin"));
    assert_eq!((z.at.line, z.at.column, z.at.end_column), (4, 13, 16));
    assert_eq!(b.inputs.len(), 2);
    for bad in [
        "inst a = M[]()",
        "inst a = M(a)",
        "inst a = M[W=1,]()",
        "let z=a.",
        "let z=a.b.c",
        "drive q=0 inst a=M()",
    ] {
        assert!(
            parse(&format!("module T(out q:bit){{ {bad} }}")).is_err(),
            "{bad}"
        );
    }
}

#[test]
fn where_requires_one_comparison_per_clause() {
    for op in ["==", "!=", "<", "<=", ">", ">="] {
        let m = parse(&format!(
            "module M(out q:bit) where X {op} W*2 + 1 where exact_div(X,2)>=(W-1) {{ drive q=0 }}"
        ))
        .unwrap();
        assert_eq!(m.constraints.len(), 2);
        let ExprKind::Binary(name, _, rhs) = &m.constraints[0].kind else {
            panic!("expected comparison");
        };
        assert_eq!(name, op);
        assert!(matches!(&rhs.kind, ExprKind::Binary(name, ..) if name == "+"));
    }
    for clause in ["", "W", "W = 1", "1 <= W <= 16", "W == X ? W : X", "W >"] {
        let e = parse(&format!(
            "module M(out q:bit)\n where {clause} {{ drive q=0 }}"
        ))
        .unwrap_err();
        assert_eq!(
            (e.code, e.at.line, e.at.column),
            ("E_CONSTRAINT", 2, 2),
            "{clause}"
        );
    }
}
