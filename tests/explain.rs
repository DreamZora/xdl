//! Query the actual build; a package version alone cannot tell us its feature set.
use std::process::Command;

fn query(args: &[&str], ok: bool) -> String {
    let output = Command::new(env!("CARGO_BIN_EXE_xdl"))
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
            xdl::compile("example.xdl", &text, &Default::default()).unwrap();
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
        let error = xdl::compile("example.xdl", &source, &Default::default()).unwrap_err();
        assert_eq!(error.code, code);
        assert!(error.at.end_column > error.at.column);
    }
}

#[test]
fn search_terms_route_to_enabled_examples_not_new_builtins() {
    let index = query(&[], true);
    for (name, terms) in [
        ("syntax", &["arithmetic"][..]),
        ("parameters", &["where"]),
        ("if", &["generate"]),
        ("array_collect", &["array", "arrays"]),
        ("unpack", &["pack"]),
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
            include_str!("../experiments/stage157/missed/concat.xdl"),
            "E_CALL",
        ),
        (
            include_str!("../experiments/stage157/missed/mode.xdl"),
            "E_TYPE",
        ),
        (
            include_str!("../experiments/stage157/missed/bit.xdl"),
            if cfg!(feature = "static-generate") {
                "E_NAME"
            } else {
                "E_SYNTAX"
            },
        ),
    ] {
        let e = xdl::compile("bad.xdl", bad, &Default::default()).unwrap_err();
        assert_eq!(e.code, code);
        assert_eq!(e.at.line, 2);
    }
}

#[cfg(all(feature = "static-generate", feature = "named-data"))]
#[test]
fn arrays_need_their_own_constructor() {
    let text =
        query(&["unpack"], true).replace("let items = Pair(raw)", "let items = unpack(Pair, raw)");
    let error = xdl::compile("layout.xdl", &text, &Default::default()).unwrap_err();
    assert_eq!(error.code, "E_TYPE");
    assert!(error.message.contains("record"), "{error:?}");
}

#[test]
fn reserved_name_diagnostics_point_to_a_working_repair() {
    let broken = include_str!("../experiments/stage157/missed/reserved.xdl");
    let mut draft = broken.to_owned();
    for (reserved, replacement, line) in [("low", "lo", 2), ("high", "hi", 3)] {
        let e = xdl::compile("bad.xdl", &draft, &Default::default()).unwrap_err();
        assert_eq!(e.code, "E_NAME");
        assert_eq!(
            (e.at.line, e.at.column, e.at.end_column),
            (line, 9, 9 + reserved.len())
        );
        assert!(e.message.contains("xdl explain E_NAME"), "{e:?}");
        assert!(
            e.message.contains(&format!("Try '{reserved}_data'")),
            "{e:?}"
        );
        draft = draft.replace(reserved, replacement);
    }
    xdl::compile("fixed.xdl", &draft, &Default::default()).unwrap();
    let example = query(&["E_NAME"], true);
    assert!(example.contains(&draft));
}
