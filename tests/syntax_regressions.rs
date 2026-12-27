//! Stage 44a checks the parser itself, before unrelated elaboration diagnostics.
use xdl::{compile, syntax, Error};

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
    for word in ["bits", "exact_div", "cat", "slice", "bit_at"] {
        let text = format!("module T(out q:bit){{drive q={word}}}");
        reject(&text, "E_SYNTAX", word);
    }
    // Contextual words and the five expression built-ins remain usable.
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
        ("module T(in x:bad){}", "clock, reset, bit or uint"),
        ("module T(out x:bad){}", "bit or uint"),
        (
            "module T(in c:clock){domain d=rising(c) reset none sync d {reg r:bad}}",
            "bit or uint",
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
