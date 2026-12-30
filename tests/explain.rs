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
        ("parameters", true),
        ("if", cfg!(feature = "static-generate")),
        (
            "array_collect",
            cfg!(all(feature = "static-generate", feature = "named-data")),
        ),
        ("E_SYNTAX", true),
        ("E_TYPE", true),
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
    query(&["missing"], false);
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
