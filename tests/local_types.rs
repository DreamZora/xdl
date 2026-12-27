//! F15 and F17. All builds keep the same untyped expressions and declaration order.
use xdl::{compile, Error};

fn rejected(text: &str, code: &str, token: &str) -> Error {
    let error = compile("local.xdl", text, &Default::default()).unwrap_err();
    let at = error.at;
    let line = text.lines().nth(at.line - 1).unwrap();
    assert_eq!(error.code, code, "{error:?}");
    assert_eq!(&line[at.column - 1..at.end_column - 1], token, "{error:?}");
    error
}

fn module(binding: &str) -> String {
    format!(
        "module P[W:pos=8](in cond:bit, out q:uint[W]) {{
    let {binding}
    drive q = v
}}"
    )
}

#[test]
fn missing_width_points_to_the_expression_that_needs_a_type() {
    for (expr, token, hint) in [
        ("cond ? 128 : 127", "?", "typed branch"),
        ("255 +% 1", "+%", "Give one operand"),
        ("(1 == 2) ? 0 : 1", "==", "Give one operand"),
        ("127", "127", "target width"),
    ] {
        let error = rejected(&module(&format!("v = {expr}")), "E_TYPE", token);
        assert!(error.message.contains(hint), "{error:?}");
        assert!(!error.message.contains("Uint("), "{error:?}");
    }
    let text = module("v = cond ? 128 : cond ? 2 : 0");
    let error = rejected(&text, "E_TYPE", "?");
    assert_eq!(
        error.at.column,
        text.lines().nth(1).unwrap().rfind('?').unwrap() + 1
    );
    let direct = "module P(in cond:bit, out q:uint[8]) { drive q = cond ? 128 : 127 }";
    compile("local.xdl", direct, &Default::default()).unwrap();
}

#[test]
fn reserved_words_keep_their_span_and_get_an_unused_name() {
    for word in ["accept", "send", "from", "step", "pos"] {
        let text = format!(
            "module P(in {word}_data:bit, out q:bit) {{
    let {word} = {word}_data // {word}_data_2
    let {word}_data_1 = {word}
    drive q = {word}_data_1
}}"
        );
        let e = rejected(&text, "E_NAME", word);
        assert_eq!((e.at.line, e.at.column), (2, 9));
        let suggestion = format!("{word}_data_2");
        assert!(e.message.contains("reserved"), "{e:?}");
        assert!(e.message.contains(&suggestion), "{e:?}");
        let fixed = text
            .replace(&format!("let {word} ="), &format!("let {suggestion} ="))
            .replace(&format!("= {word}\n"), &format!("= {suggestion}\n"));
        compile("local.xdl", &fixed, &Default::default()).unwrap();
    }
    let e = rejected(
        "module Q(in channel:bit, out q:bit) { drive q=channel }",
        "E_NAME",
        "channel",
    );
    assert!(e.message.contains("channel_data") && e.message.contains("callers"));
    let e = rejected("module Q(in 123:bit) {}", "E_NAME", "123");
    assert!(!e.message.contains("reserved"));
}

#[test]
fn late_declaration_points_back_to_the_first_statement() {
    for (before, after, keyword, boundary) in [
        ("next x = x", "let late = x", "let", "next"),
        (
            "next x = x\n    drive q = x",
            "inst u = Child()",
            "inst",
            "next",
        ),
        ("drive q = x", "let late = x", "let", "drive"),
        ("drive q = x", "inst u = Child()", "inst", "drive"),
        ("drive q = x", "next x = x", "next", "drive"),
    ] {
        let text = format!(
            "module Q(in clk:clock, in rst:bit, out q:bit) {{
  sync rising(clk) reset high(rst) {{
    reg x:bit = 0
    {before}
    {after}
  }}
}}"
        );
        let error = rejected(&text, "E_SYNTAX", keyword);
        assert_eq!(
            (error.at.line, error.at.column),
            (4 + before.lines().count(), 5)
        );
        assert!(
            error.message.contains(&format!("before {boundary} at 4:5")),
            "{error:?}"
        );
    }
}

#[test]
fn suffixes_are_not_part_of_local_types() {
    for token in ["128u8", "2_55u8", "0u0", "1s8", "1us", "1uW"] {
        rejected(&module(&format!("v = {token}")), "E_SYNTAX", token);
    }
}
