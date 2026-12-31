use super::*;

fn syntax_error(src: &str, line: usize, column: usize, text: &str) -> String {
    let err = parse(src).unwrap_err();
    assert_eq!(err.code, "E_SYNTAX", "{err:?}");
    assert_eq!(
        (err.at.line, err.at.column, err.at.end_column),
        (line, column, column + text.len()),
        "{err:?}"
    );
    assert_eq!(
        &src.lines().nth(line - 1).unwrap()[column - 1..column - 1 + text.len()],
        text
    );
    err.message
}

#[test]
fn type_hints_distinguish_unknown_names_and_qualified_references() {
    let plain = syntax_error("module T(in a:Word){ }", 1, 15, "Word");
    assert!(
        plain.contains("struct or enum") && plain.contains("this module"),
        "{plain}"
    );
    let qualified = syntax_error("module T(in a:R.Word){ }", 1, 15, "R");
    assert!(
        qualified.contains("R.Word") && qualified.contains("unqualified"),
        "{qualified}"
    );
    for wrong in ["int[3]", "", "R.", "R.0", "a.b.c"] {
        let message = parse(&format!("module T(in a:{wrong}){{ }}"))
            .unwrap_err()
            .message;
        assert!(
            !message.contains("struct or enum") && !message.contains("unqualified"),
            "{message}"
        );
    }
    parse("module T(in a:Word){ struct Word{ok:bit} }").unwrap();
}

#[cfg(feature = "native")]
#[test]
fn stage91_mutations_keep_their_original_source_token() {
    let stage =
        include_str!("../../../experiments/stage91/composition/fixture/blocks/demo/Stage.xum");
    let word = "struct Word { valid:bit, data:uint[W] }";
    let link = "interface Link { out data:uint[W], out valid:bit, in ready:bit }";
    let missing = syntax_error(&stage.replace(word, ""), 8, 15, "Word");
    assert!(missing.contains("this module"), "{missing}");
    let qualified = syntax_error(&stage.replace("let r:Word", "let r:R.Word"), 8, 15, "R");
    assert!(
        qualified.contains("R.Word") && qualified.contains("unqualified"),
        "{qualified}"
    );
    let late = stage.replace(
        &format!("{word}\n    {link}"),
        &format!("{link}\n    {word}"),
    );
    let message = syntax_error(&late, 4, 5, "struct");
    assert!(
        message.contains("before interface") && message.contains("fn"),
        "{message}"
    );
    parse(&stage.replace("out data:uint[W]", "out data:Word")).unwrap();
    let bad_field = parse(&stage.replace("out data:uint[W]", "out data:Missing")).unwrap_err();
    assert_eq!(bad_field.code, "E_INTERFACE");
    assert!(!bad_field.message.contains("this module"));

    let fold = include_str!("../../../experiments/stage91/types/Fold.xum");
    let call = "update(bit_at(data, 0), bit_at(data, 0), mode)";
    let direct = fold.replace(
        &format!("let probe = {call}\n    drive valid = probe.valid"),
        &format!("drive valid = {call}.valid"),
    );
    let message = syntax_error(&direct, 20, 65, ".");
    assert!(
        message.contains("let") && message.contains("valid"),
        "{message}"
    );
    parse(fold).unwrap();
}

#[cfg(feature = "pure-functions")]
#[test]
fn only_complete_module_level_function_declarations_trigger_order_hints() {
    let prefix = "module T(in x:bit){fn keep(v:bit)->bit{return v";
    for (kind, body) in [("enum", "A"), ("struct", "v:bit")] {
        let declaration = format!("{kind} Mode {{{body}}}");
        let late = format!("{prefix}}}\n{declaration}}}");
        let message = syntax_error(&late, 2, 1, kind);
        assert!(
            message.contains("before interface") && message.contains("fn"),
            "{message}"
        );
        let unclosed = format!("{prefix}\n{declaration}}}");
        assert_eq!(
            syntax_error(&unclosed, 2, 1, kind),
            format!("expected }}, got {kind}")
        );
    }
}

#[cfg(feature = "interfaces")]
#[test]
fn missing_interface_brace_keeps_the_original_diagnostic() {
    let source = "module T(in x:bit){interface I{out y:bit\nstruct Word{v:bit}}";
    assert_eq!(
        syntax_error(source, 2, 1, "struct"),
        "expected }, got struct"
    );
}

#[cfg(feature = "pure-functions")]
#[test]
fn suggest_a_binding_only_for_a_record_return_and_an_existing_field() {
    let prefix = "module T(in x:bit,out y:bit){
        struct Word{v:bit} enum Op{A,B}
        fn make(b:bit)->Word{return Word(v=b)}
        fn flag(b:bit)->bit{return b}
        fn choose(b:bit)->Op{return Op.A}";
    for bad in [
        "flag(x).v",
        "choose(x).A",
        "make(x).missing",
        "make(x).v(x)",
        "make(x).",
        "make(x).0",
        "make(x,x).v",
        "unknown(x).v",
        "bit_at(x,0).v",
        "Word(v=x).v",
        "(x).v",
    ] {
        let error = parse(&format!("{prefix} drive y={bad}}}")).unwrap_err();
        assert_eq!(error.code, "E_SYNTAX", "{bad}");
        assert!(!error.message.contains("let"), "{bad}: {error:?}");
    }
    let message = syntax_error(&format!("{prefix}\ndrive y=make(x).v}}"), 6, 16, ".");
    assert!(
        message.contains("let") && message.contains("make"),
        "{message}"
    );
    let nested = format!("{prefix}\ndrive y=flag(make(x).v)}}");
    let message = syntax_error(&nested, 6, 21, ".");
    assert!(
        message.starts_with("expected ), got .") && message.contains("let"),
        "{message}"
    );
    parse(&format!("{prefix} let w=make(x) drive y=w.v}}")).unwrap();
}
