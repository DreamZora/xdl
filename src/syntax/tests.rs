use super::*;

mod constants;
mod headers;
#[cfg(feature = "named-data")]
mod named_diagnostics;
mod verified;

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
            #[cfg(feature = "named-data")]
            ExprKind::WordArgument(_) => panic!(),
            #[cfg(all(feature = "pure-functions", feature = "named-data"))]
            ExprKind::GenericCall(..) => panic!(),
            ExprKind::Call(_, _) | ExprKind::PackedWidth(_) => panic!(),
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
        #[cfg(not(feature = "named-data"))]
        "let z=a.b.c.d",
        #[cfg(not(any(feature = "interfaces", feature = "named-data")))]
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

#[test]
fn timing_targets_are_exact_instance_paths() {
    let body = "{ clock clk = 20ns }";
    let source = format!("timing for Pair.wide.counter {body}");
    let (path, entries) = parse_timing(&source).unwrap();
    assert_eq!(path.text, "Pair.wide.counter");
    assert_eq!(
        &source[path.at.column - 1..path.at.end_column - 1],
        path.text
    );
    assert!(matches!(&entries[..], [Timing::Clock { .. }]));
    for bad in ["Pair.", "Pair..counter", "Pair.*", "Pair.wide[0]", "Pair.0"] {
        assert!(
            parse_timing(&format!("timing for {bad} {body}")).is_err(),
            "{bad}"
        );
    }
}

#[test]
fn inline_and_external_io_delays_keep_units_signs_and_edge() {
    let body = "{
        input en_a relative rising(clk) min 0.2ns max 1.1ns
        output a relative falling(clk) min -0.3ns max +1_600ps
    }";
    let (_, file) = parse_timing(&format!("timing for Pair {body}")).unwrap();
    let module = parse(&format!(
        "module Pair(in clk:clock, in en_a:bit, out a:bit) {{ timing {body} drive a=en_a }}"
    ))
    .unwrap();
    for entries in [file, module.timing] {
        let [Timing::Io(input), Timing::Io(output)] = &entries[..] else {
            panic!("expected two I/O declarations");
        };
        assert!(input.input && input.rising);
        assert_eq!((&*input.port.text, &*input.clock.text), ("en_a", "clk"));
        assert!(!output.input && !output.rising);
        assert_eq!((&*output.port.text, &*output.clock.text), ("a", "clk"));
        assert_eq!((output.at.line, output.at.column), (3, 9));
        let IoDelay::Direct { min, max } = &output.delay else {
            panic!("expected direct output delay");
        };
        assert_eq!((&*min.value, &*min.unit), ("-0.3", "ns"));
        assert_eq!((&*max.value, &*max.unit), ("1600", "ps"));
        let line = body.lines().nth(2).unwrap();
        assert_eq!(&line[min.at.column - 1..min.at.end_column - 1], "-0.3ns");
        assert_eq!(&line[max.at.column - 1..max.at.end_column - 1], "+1_600ps");
    }
}

#[test]
fn detailed_output_requires_trace_receiver_and_clock_skew_in_order() {
    let entry = "output a relative rising(clk) {
        trace min 0.2ns max 0.6ns
        receiver setup 1ns hold 0.5ns
        clock_skew min -30ps max +10ps
    }";
    let parse_entry = |entry: &str| parse_timing(&format!("timing for Pair {{ {entry} }}"));
    let (_, entries) = parse_entry(entry).unwrap();
    let Timing::Io(io) = &entries[0] else {
        panic!()
    };
    let IoDelay::Output {
        trace_min,
        trace_max,
        setup,
        hold,
        skew_min,
        skew_max,
    } = &io.delay
    else {
        panic!("expected board and receiver components");
    };
    let values = [trace_min, trace_max, setup, hold, skew_min, skew_max];
    assert_eq!(
        values.map(|q| q.value.as_str()),
        ["0.2", "0.6", "1", "0.5", "-30", "10"]
    );
    for (old, new) in [
        ("output", "input"),
        ("trace min", "trace max"),
        (" max 0.6ns", ""),
        ("setup 1ns hold 0.5ns", "hold 0.5ns setup 1ns"),
        (" hold 0.5ns", ""),
        ("clock_skew min -30ps max +10ps", ""),
        ("clock_skew min", "clock_skew"),
        (" max +10ps", ""),
    ] {
        let e = parse_entry(&entry.replace(old, new)).unwrap_err();
        assert_eq!(e.code, "E_TIMING_SYNTAX", "{old}: {e:?}");
    }
}

#[test]
fn io_grammar_does_not_relax_unsigned_clock_syntax() {
    for (entry, code) in [
        ("input rst", "E_TIMING_UNSUPPORTED"),
        (
            "input x relative both(c) min 1ns max 2ns",
            "E_TIMING_UNSUPPORTED",
        ),
        ("input x relative rising(c) max 2ns", "E_TIMING_SYNTAX"),
        ("input x relative rising(c) min 1ns", "E_TIMING_SYNTAX"),
        (
            "output y relative rising(c) min --1ns max 2ns",
            "E_TIMING_VALUE",
        ),
        (
            "output y relative rising(c) min -1 max 2ns",
            "E_TIMING_UNIT",
        ),
        ("clock c = -1ns", "E_TIMING_VALUE"),
        ("clock c = period(2ns,rise=-1ns,fall=1ns)", "E_TIMING_VALUE"),
    ] {
        let e = parse_timing(&format!("timing for M {{ {entry} }}")).unwrap_err();
        assert_eq!(e.code, code, "{entry}: {e:?}");
    }
    parse("module input(in output:bit,out relative:bit){let trace=output drive relative=trace}")
        .unwrap();
}

#[test]
fn parse_memory_ports_in_binding_order() {
    let source = "module M(in clk:clock, in rst:bit) {
        sync rising(clk) reset high(rst) {
            rom table: uint[5] depth 1 + 2 init seed
            ram outbox: uint[5] depth 4
            port a = read_now(table, 0)
            let b = a
            port c = read_new(outbox, 1, 1)
            write outbox(2, b, 1, 0)
        }
    }";
    let m = parse(source).unwrap();
    let block = &m.blocks[0];
    assert!(block.memories[0].read_only);
    assert_eq!(block.memories[0].image.as_ref().unwrap().text, "seed");
    assert!(matches!(&block.memories[0].depth.kind, ExprKind::Binary(op, ..) if op == "+"));
    assert!(!block.memories[1].read_only);
    let [Binding::Read(a), Binding::Let(..), Binding::Read(c)] = &block.bindings[..] else {
        panic!("read ports must retain lexical order");
    };
    assert!(a.enable.is_none() && c.enable.is_some());
    assert_eq!(c.at.line, 7);
    assert!(block.writes[0].mask.is_some());
    for (old, new) in [
        ("init seed", "init lib.seed"),
        ("init seed", "init 42"),
        ("table, 0", "table, 0, 1"),
        ("outbox, 1, 1", "outbox, 1"),
        ("write outbox(2, b, 1, 0)", "write outbox(2, b)"),
        (
            "write outbox(2, b, 1, 0)",
            "write outbox(2, b, 1) let late = c",
        ),
    ] {
        assert!(parse(&source.replace(old, new)).is_err(), "{new}");
    }
}

#[test]
fn channel_order_and_endpoint_spans() {
    let fifo = include_str!("../../examples/storage/async_fifo.xdl");
    let m = parse(fifo).unwrap();
    let ch = &m.channels[0];
    assert!(matches!(ch.protocol, Protocol::AsyncFifo { .. }));
    assert_eq!((&*ch.source.text, &*ch.destination.text), ("src", "dst"));
    let send = &m.blocks[0].endpoints[0];
    let accept = &m.blocks[1].endpoints[0];
    assert!(send.sending && send.payload.is_some());
    assert!(!accept.sending && accept.payload.is_none());
    assert!(
        ch.name.at.line < send.channel.at.line && send.channel.at.line < accept.channel.at.line
    );
    for misplaced in [
        fifo.replace(
            "send link",
            "let ok = valid_in drive ready_in = ok send link",
        ),
        fifo.replace("accept link(ready_out)", "accept link(ready_out, 1)"),
        fifo.replace("async_fifo[W, D]", "async_fifo[W]"),
    ] {
        assert_eq!(parse(&misplaced).unwrap_err().code, "E_SYNTAX");
    }
}
