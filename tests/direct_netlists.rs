use std::collections::BTreeMap;
use xumi::{compile, project::Project, rtl};

#[test]
fn carry_bit_and_reset_literal_survive_the_native_word_boundary() {
    let design = compile(
        "reset.xum",
        r#"
module Wide(in c: clock, in rn: bit, in a: uint[64], in b: uint[64], out y: uint[65]) {
    sync falling(c) reset low(rn) {
        reg q: uint[65] = 18446744073709551617
        next q = a +& b
        drive y = q
    }
}"#,
        &Default::default(),
    )
    .unwrap();
    let words = rtl::emit(&design, "rtlil", true).unwrap();
    assert!(words.contains("parameter \\Y_WIDTH 65\n"));
    assert!(words.contains(&format!("parameter \\SRST_VALUE 65'1{}1\n", "0".repeat(63))));
    let gates = rtl::emit(&design, "gates", true).unwrap();
    assert_eq!(gates.matches("cell $_SDFF_NN1_ ").count(), 2);
    assert_eq!(gates.matches("cell $_SDFF_NN0_ ").count(), 63);
    assert!(!gates.contains("cell $add"));
    assert!(gates.contains("connect \\Q \\q [64]"));
}

#[test]
fn source_strings_are_escaped_and_not_needed_for_sync_attributes() {
    let d = compile(
        "dir/\"odd\"\\file\nend.xum",
        include_str!("../examples/clocks/level.xum"),
        &Default::default(),
    )
    .unwrap();
    for target in ["rtlil", "gates"] {
        let plain = rtl::emit(&d, target, false).unwrap();
        let marked = rtl::emit(&d, target, true).unwrap();
        assert_eq!(plain.matches("attribute \\ASYNC_REG").count(), 3);
        assert!(marked.contains(r#"dir/\"odd\"\\file\\nend.xum:"#));
        assert_eq!(
            marked
                .lines()
                .filter(|s| !s.contains("attribute \\src "))
                .collect::<Vec<_>>(),
            plain.lines().collect::<Vec<_>>()
        );
    }
}

#[test]
fn excessive_width_fails_before_materializing_and_does_not_poison_reuse() {
    let mut project = Project::default();
    let files = BTreeMap::from([(
        "wide.xum".into(),
        "module Wide[W: pos = 8](in a: uint[W], out y: uint[W]) { drive y = a }".into(),
    )]);
    for (width, word_ok) in [(400000u64, true), (2147483648, false)] {
        let params = BTreeMap::from([("W".to_string(), width.into())]);
        let build = project.build(&files, "wide.xum", &params).unwrap();
        let err = build.rtl("gates", false, false).unwrap_err();
        assert_eq!(err.code, "E_TARGET");
        assert_eq!(err.source.as_deref(), Some("wide.xum"));
        assert_eq!(build.rtl("rtlil", false, false).is_ok(), word_ok);
    }
    let build = project
        .build(&files, "wide.xum", &Default::default())
        .unwrap();
    assert!(build
        .rtl("gates", false, false)
        .unwrap()
        .contains("connect \\y \\a"));
}
