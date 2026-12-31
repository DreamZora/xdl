//! Stage 44a checks the parser itself, before unrelated elaboration diagnostics.
use xumi::{compile, syntax, Error};

fn reject(text: &str, code: &str, token: &str) -> Error {
    let e = syntax::parse(text).unwrap_err();
    let index = text.rfind(token).unwrap();
    let prefix = &text[..index];
    let row = prefix.matches('\n').count() + 1;
    let column = prefix.rsplit('\n').next().unwrap().chars().count() + 1;
    assert_eq!(
        (e.code, e.at.line, e.at.column, e.at.end_column),
        (code, row, column, column + token.chars().count()),
        "{e:?} for {text:?}"
    );
    e
}

#[test]
fn missing_expressions_do_not_consume_the_following_statement() {
    for keyword in [
        "drive", "let", "inst", "reg", "next", "port", "send", "accept", "write",
    ] {
        for partial in ["", "x |", "x ?", "x ? 1 :", "cat(x,", "!("] {
            let text = format!(
                "module T(in x:bit,out q:bit){{ let a = {partial} // 缺失\r\n    {keyword} q=x }}"
            );
            let error = reject(&text, "E_SYNTAX", keyword);
            assert!(error.message.contains("expression"), "{error:?}");
        }
    }
}

#[test]
fn reserved_words_are_not_names_in_expressions() {
    for word in ["if", "reset", "clock", "uint", "next", "read_new", "where"] {
        for suffix in ["", "(x)", ".pin"] {
            let text = format!("module T(in x:bit,out q:bit){{drive q={word}{suffix}}}");
            reject(&text, "E_SYNTAX", word);
        }
    }
    reject("module T(in x:uint[clock]){}", "E_SYNTAX", "clock");
    for word in ["$bits", "$floor_div", "$ceil_div", "cat", "slice", "bit_at"] {
        let text = format!("module T(out q:bit){{drive q={word}}}");
        reject(&text, "E_SYNTAX", word);
    }
    // Contextual words and the original five calls remain usable.
    let text = "module T(in timing:bit, in import:bit, out q:bit) {
        const W=bits(exact_div(6,2))
        let init=cat(import,timing)
        let rom=slice(init,W-1,0)
        drive q=bit_at(rom,0)
    }";
    compile("t", text, &Default::default()).unwrap();
    // Unknown ordinary functions and wrong arity still reach the call checker.
    for call in ["unknown(1)", "cat(1)"] {
        let text = format!("module T(out q:bit){{drive q={call}}}");
        syntax::parse(&text).unwrap();
        assert_eq!(
            compile("t", &text, &Default::default()).unwrap_err().code,
            "E_CALL"
        );
    }
}

#[test]
fn invalid_types_and_domain_annotations_recommend_legal_options() {
    for (text, names) in [
        (
            "module T(in x:bad){}",
            "clock, reset, bit, uint[width] or sint[width]",
        ),
        ("module T(out x:bad){}", "bit, uint[width] or sint[width]"),
        (
            "module T(in c:clock){domain d=rising(c) reset none sync d {reg r:bad}}",
            "bit, uint[width] or sint[width]",
        ),
    ] {
        let e = reject(text, "E_SYNTAX", "bad");
        assert!(e.message.contains(names), "{e:?}");
    }
    for tag in ["@d @other", "@async @other"] {
        let text = format!("module T(in x:bit {tag}){{}}");
        let e = reject(&text, "E_TIMING_ATTRIBUTE", "other");
        assert!(
            e.message.contains("domain") && !e.message.contains("period"),
            "{e:?}"
        );
    }
    let e = reject(
        "module T(in r:reset @other){}",
        "E_TIMING_ATTRIBUTE",
        "other",
    );
    assert!(e.message.contains("reset") && !e.message.contains("period"));
    // Bare @period can still name a domain. Only @period(...) targets a clock.
    syntax::parse("module T(in x:bit @period, in c:clock @period(1ns)){}").unwrap();
}

#[test]
fn control_and_data_types_remain_distinct() {
    for (decl, code) in [
        ("out y:clock", "E_SYNTAX"),
        ("out y:reset", "E_SYNTAX"),
        ("out y:uint[]", "E_SYNTAX"),
        ("out y:uint[0]", "E_RANGE"),
        ("out y:uint[1]", "E_TYPE"),
    ] {
        let text = format!("module T(in x:bit, {decl}){{drive y=x}}");
        assert_eq!(
            compile("t", &text, &Default::default()).unwrap_err().code,
            code
        );
    }
}

#[test]
fn unclocked_state_errors_point_to_the_statement_and_require_a_clock() {
    for (stmt, keyword, code) in [
        ("reg r:bit=0", "reg", "E_CLOCK"),
        ("next q = x", "next", "E_CLOCK"),
        ("port y = read_now(bank, x)", "port", "E_RAM"),
        ("write bank(x, x, x)", "write", "E_RAM"),
    ] {
        for prior in ["", "let prior = x", "drive q=x"] {
            let text = format!("module T(in x:bit,out q:bit){{{prior}\n{stmt}}}");
            let err = reject(&text, code, keyword);
            assert!(err.message.contains("sync block"), "{err:?}");
            assert!(!err.message.contains("Move"), "{err:?}");
        }
    }
}

#[test]
fn memory_port_annotations_are_invalid_even_in_an_eligible_block() {
    reject("module T(in x:bit){ port y:bit = x }", "E_SYNTAX", ":");
    let ram = include_str!("../examples/storage/ram.xum");
    compile("ram", ram, &Default::default()).unwrap();
    let annotated = ram.replace("port result =", "port result: uint[W] =");
    reject(&annotated, "E_SYNTAX", ":");
}

#[test]
fn late_declarations_identify_the_first_missed_boundary() {
    for (prior, stmt, boundary) in [
        ("let y=x", "reg r:bit", "let"),
        ("ram m:uint[1] depth 2", "reg r:bit", "ram"),
        ("sync_level s=x", "reg r:bit", "sync_level"),
        ("ram m:uint[1] depth 2", "sync_level s=x", "ram"),
        ("let y=x", "ram m:uint[1] depth 2", "let"),
        ("next r=x", "rom m:uint[1] depth 2", "next"),
        ("next r=x", "send link(x)", "next"),
        ("drive q=x", "accept link(x)", "drive"),
        ("send link(x)", "write m(0, x, x)", "send"),
        ("drive q=x", "write m(0, x, x)", "drive"),
    ] {
        let text = format!(
            "module T(in c:clock,in x:bit @d,out q:bit @d){{domain d=rising(c) reset none\n\
             sync d {{ {prior}\n{stmt} }} }}"
        );
        let word = stmt.split_whitespace().next().unwrap();
        let err = reject(&text, "E_SYNTAX", word);
        assert!(
            err.message
                .contains(&format!("Move {word} before {boundary} at 2:10")),
            "{err:?}"
        );
    }
}

#[test]
fn ambiguous_newlines_cannot_hide_hardware_or_constraints() {
    for separator in ["\r", "\u{85}", "\u{2028}", "\u{2029}"] {
        let comment = format!("// 注🙂{separator}");
        let preamble = format!("{comment}import math as M\nmodule T(in x:bit){{}}");
        let err = reject(&preamble, "E_SYNTAX", separator);
        assert!(err.message.contains("LF or CRLF"));
        assert_eq!(syntax::header(&preamble).unwrap_err().at, err.at);
        assert_eq!(syntax::module_name(&preamble).unwrap_err().at, err.at);
        let body =
            format!("module T(in x:bit,out q:bit){{\r\n    drive q=x {comment}drive q=!x\n}}");
        // Unused module bodies are deliberately not lexed by the index.
        assert_eq!(syntax::module_name(&body).unwrap().text, "T");
        let err = reject(&body, "E_SYNTAX", separator);
        assert_eq!(
            compile("t", &body, &Default::default()).unwrap_err().at,
            err.at
        );
        let timing = format!("timing for T {{clock clk=1ns {comment}clock clk=2ns\n}}");
        let e = syntax::parse_timing(&timing).unwrap_err();
        assert_eq!(e.code, "E_SYNTAX");
        assert_eq!(
            e.at.column,
            timing
                .find(separator)
                .map(|p| timing[..p].chars().count() + 1)
                .unwrap()
        );
        let path = format!("import K from \"foo{separator}bar.xum\" module T(in x:bit){{}}");
        let err = reject(&path, "E_SYNTAX", separator);
        assert_eq!(syntax::header(&path).unwrap_err().at, err.at);
        reject(
            &format!("module{separator}T(in x:bit){{}}"),
            "E_SYNTAX",
            separator,
        );
    }
    reject("module T(in x:bit){}\r", "E_SYNTAX", "\r");
}

#[test]
fn accepted_newlines_and_eof_positions_are_unchanged() {
    for separator in ["\n", "\r\n"] {
        let text = [
            "// 注🙂",
            "　module T(in x:bit,out q:bit){",
            "drive q=x // 🙂",
            "}",
        ]
        .join(separator);
        let parsed = syntax::parse(&text).unwrap();
        assert_eq!((parsed.name.at.line, parsed.name.at.column), (2, 9));
        compile("t", &text, &Default::default()).unwrap();
        let e = syntax::parse(&format!("module T(in x:bit){{{separator}")).unwrap_err();
        assert_eq!((e.at.line, e.at.column, e.at.end_column), (2, 1, 1));
    }
}

#[test]
fn expression_limits_include_the_boundary_before_rejecting_excess() {
    for n in [96, 97, 1024] {
        for expr in [
            format!("{}x", "!".repeat(n)),
            format!("{}x{}", "(".repeat(n), ")".repeat(n)),
            format!("{}x", "x|".repeat(n)),
            format!("{}x", "x?x:".repeat(n)),
            format!("{}x{}", "bits(".repeat(n), ")".repeat(n)),
            format!("{}x{}", "$bits(".repeat(n), ")".repeat(n)),
            format!("{}1", "1/".repeat(n)),
        ] {
            let text = format!("module T(in x:bit,out y:bit){{ drive y={expr} }}");
            let parsed = syntax::parse(&text);
            if n == 96 {
                parsed.unwrap();
            } else {
                assert_eq!(parsed.unwrap_err().code, "E_LIMIT");
            }
        }
    }
}

#[test]
fn every_incomplete_prefix_is_rejected_without_a_panic() {
    let module = "import math.bits as M\nmodule T[W:pos=8](in x:uint[W],out q:bit) where W>0 {
        inst u=M.Probe[W=W](d=x)
        let y=!u.empty
        drive q=y ? bit_at(u.bits_out,W-1) : 0
    }";
    let library =
        "library L { export Probe from \"探针/甲.xum\" private Inner from \"inner.xum\" }";
    let timing = "timing for T.u { clock c=period(10ns,rise=0ns,fall=5ns) }";
    syntax::parse(module).unwrap();
    syntax::header(library).unwrap();
    syntax::parse_timing(timing).unwrap();
    for (i, _) in module.char_indices() {
        assert!(syntax::parse(&module[..i]).is_err(), "{i}");
    }
    for (i, _) in library.char_indices() {
        assert!(syntax::header(&library[..i]).is_err(), "{i}");
    }
    for (i, _) in timing.char_indices() {
        assert!(syntax::parse_timing(&timing[..i]).is_err(), "{i}");
    }
}
