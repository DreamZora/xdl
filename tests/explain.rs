//! Query the actual build; a package version alone cannot tell us its feature set.
use std::process::Command;

fn query(args: &[&str], ok: bool) -> String {
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .arg("explain")
        .args(args)
        .output()
        .unwrap();
    assert_eq!(output.status.success(), ok, "{output:?}");
    if ok {
        assert!(output.stderr.is_empty(), "{output:?}");
        String::from_utf8(output.stdout).unwrap()
    } else {
        assert!(output.stdout.is_empty(), "{output:?}");
        let message = String::from_utf8(output.stderr).unwrap();
        assert!(message.contains("E_REQUEST"), "{message}");
        message
    }
}

#[test]
fn index_and_circuits_follow_the_build() {
    let index = query(&[], true);
    assert_eq!(index, query(&["--help"], true));
    for (name, enabled) in [
        ("syntax", true),
        ("sync", true),
        ("cat", true),
        ("bit_at", true),
        ("ram", true),
        ("sar", cfg!(feature = "word-ops")),
        ("parameters", true),
        ("if", cfg!(feature = "static-generate")),
        (
            "array_collect",
            cfg!(all(feature = "static-generate", feature = "named-data")),
        ),
        (
            "unpack",
            cfg!(all(feature = "static-generate", feature = "named-data")),
        ),
        ("E_SYNTAX", true),
        ("E_TYPE", true),
        ("E_NAME", true),
        ("E_DIV", true),
    ] {
        let listed = index
            .lines()
            .any(|s| s.split_whitespace().next() == Some(name));
        assert_eq!(listed, enabled, "{name}");
        let text = query(&[name], enabled);
        if enabled {
            xumi::compile("example.xum", &text, &Default::default()).unwrap();
            assert!(text.contains("\"expect\":"));
        }
    }
    assert!(query(&["missing"], false).contains(&index));
    query(&["sync", "syntax"], false);
}

#[test]
fn reversing_the_suggested_repairs_reproduces_each_diagnostic() {
    for (code, good, bad) in [
        ("E_TYPE", "a < as_sint(b)", "a < b"),
        ("E_DIV", "$ceil_div(BITS, 8)", "BITS / 8"),
        (
            "E_SYNTAX",
            "reg saved: bit = 0\n        next saved = d",
            "next saved = d\n        reg saved: bit = 0",
        ),
    ] {
        let source = query(&[code], true).replace(good, bad);
        let error = xumi::compile("example.xum", &source, &Default::default()).unwrap_err();
        assert_eq!(error.code, code);
        assert!(error.at.end_column > error.at.column);
    }
}

#[test]
fn search_terms_route_to_enabled_examples_not_new_builtins() {
    let index = query(&[], true);
    for (name, terms) in [
        ("syntax", &["arithmetic", "+&"][..]),
        ("sync", &["mux"]),
        ("parameters", &["where"]),
        ("if", &["generate"]),
        ("array_collect", &["array", "arrays"]),
        ("unpack", &["pack", "struct"]),
        ("sar", &["invert", "repeat"]),
        ("cat", &["concat"]),
        ("bit_at", &["bit", "bits", "slice"]),
        ("ram", &["memory", "storage", "read_old"]),
        ("E_TYPE", &["signed", "sint"]),
        (
            "E_NAME",
            &["reserved", "keyword", "keywords", "low", "high"],
        ),
    ] {
        let enabled = index
            .lines()
            .any(|s| s.split_whitespace().next() == Some(name));
        let search = format!("[{}]", terms.join(", "));
        assert_eq!(index.contains(&search), enabled);
        for term in terms {
            let answer = query(&[term], enabled);
            if enabled {
                assert_eq!(answer, query(&[name], true));
            }
        }
    }
    for (bad, code) in [
        (
            include_str!("../experiments/stage157/missed/concat.xum"),
            "E_CALL",
        ),
        (
            include_str!("../experiments/stage157/missed/mode.xum"),
            "E_TYPE",
        ),
        (
            include_str!("../experiments/stage157/missed/bit.xum"),
            if cfg!(feature = "static-generate") {
                "E_NAME"
            } else {
                "E_SYNTAX"
            },
        ),
    ] {
        let e = xumi::compile("bad.xum", bad, &Default::default()).unwrap_err();
        assert_eq!(e.code, code);
        assert_eq!(e.at.line, 2);
    }
}

#[cfg(all(feature = "static-generate", feature = "named-data"))]
#[test]
fn arrays_need_their_own_constructor() {
    let text =
        query(&["unpack"], true).replace("let items = Pair(raw)", "let items = unpack(Pair, raw)");
    let error = xumi::compile("layout.xum", &text, &Default::default()).unwrap_err();
    assert_eq!(error.code, "E_TYPE");
    assert!(error.message.contains("record"), "{error:?}");
}

#[test]
fn reserved_name_diagnostics_point_to_a_working_repair() {
    let broken = include_str!("../experiments/stage157/missed/reserved.xum");
    let mut draft = broken.to_owned();
    for (reserved, replacement, line) in [("low", "lo", 2), ("high", "hi", 3)] {
        let e = xumi::compile("bad.xum", &draft, &Default::default()).unwrap_err();
        assert_eq!(e.code, "E_NAME");
        assert_eq!(
            (e.at.line, e.at.column, e.at.end_column),
            (line, 9, 9 + reserved.len())
        );
        assert!(e.message.contains("xumi explain E_NAME"), "{e:?}");
        assert!(
            e.message.contains(&format!("Try '{reserved}_data'")),
            "{e:?}"
        );
        draft = draft.replace(reserved, replacement);
    }
    xumi::compile("fixed.xum", &draft, &Default::default()).unwrap();
    let example = query(&["E_NAME"], true);
    assert!(example.contains(&draft));
}

#[test]
fn explain_bit_not_and_word_inversion_without_typing_an_unavailable_call() {
    let source = "module turn(in x:uint[4], out y:uint[4]) { drive y = x ^ 15 }";
    xumi::compile("turn.xum", source, &Default::default()).unwrap();
    for (op, code) in [("~", "E_SYNTAX"), ("!", "E_TYPE")] {
        let draft = source.replace("x ^ 15", &format!("{op}x"));
        let e = xumi::compile("turn.xum", &draft, &Default::default()).unwrap_err();
        assert_eq!(e.code, code);
        assert_eq!(&draft[e.at.column - 1..e.at.end_column - 1], op);
        assert!(e.message.contains("word ^ mask"), "{e:?}");
        assert_eq!(
            e.message.contains("xumi explain invert"),
            cfg!(feature = "word-ops")
        );
    }
    let flag = "module turn(in x:bit, out y:bit) { drive y = !x }";
    xumi::compile("bit.xum", flag, &Default::default()).unwrap();
}

#[cfg(feature = "static-generate")]
#[test]
fn combinational_bindings_cannot_sit_beside_a_clocked_body() {
    let decl = "module turn[ON:bool=true](in clk:clock,in rst:bit,in d:bit,out q:bit) {";
    let choose = "if ON { let v=d } else { let v=!d }";
    let block = "sync rising(clk) reset high(rst) { drive q=v }";
    for (body, token) in [
        (format!("{choose} {block}"), "sync"),
        (format!("{block} {choose}"), "if"),
    ] {
        let draft = format!("{decl} {body} }}");
        let e = xumi::compile("turn.xum", &draft, &Default::default()).unwrap_err();
        assert_eq!(e.code, "E_SYNTAX");
        assert_eq!(&draft[e.at.column - 1..e.at.end_column - 1], token);
        assert!(e.message.contains("inside sync"), "{e:?}");
    }
    let fixed = format!(
        "{decl} {} }}",
        block.replace("drive q=v", &format!("{choose} drive q=v"))
    );
    xumi::compile("turn.xum", &fixed, &Default::default()).unwrap();
}

#[cfg(feature = "static-generate")]
#[test]
fn static_state_mistakes_keep_the_first_span_and_name_a_legal_form() {
    for (draft, line, code, hint) in [
        (
            include_str!("../experiments/stage172/answers/029/1/Trial.xdl"),
            11,
            "E_SYNTAX",
            "reg at the start of sync",
        ),
        (
            include_str!("../experiments/stage172/answers/068/3/Trial.xdl"),
            21,
            "E_CALL",
            "sel ? a : b",
        ),
        (
            include_str!("../experiments/stage172/answers/074/3/Trial.xdl"),
            17,
            "E_CONST",
            "use -%",
        ),
    ] {
        let e = xumi::compile("draft.xum", draft, &Default::default()).unwrap_err();
        assert_eq!((e.at.line, e.code), (line, code));
        assert!(e.message.contains(hint), "{e:?}");
    }
    let fixed = include_str!("../experiments/stage172/suite/rtl/add/solution/Trial.xum");
    xumi::compile("fixed.xum", fixed, &Default::default()).unwrap();
}

#[cfg(feature = "pure-functions")]
#[test]
fn mux_is_still_an_ordinary_user_function() {
    let source = "module m(in a:bit, in b:bit, in s:bit, out y:bit) {
        fn mux(sel:bit, x:bit, z:bit) -> bit { return sel ? x : z }
        drive y = mux(s, a, b)
    }";
    xumi::compile("m.xum", source, &Default::default()).unwrap();
}
