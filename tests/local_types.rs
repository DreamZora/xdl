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
    let strip = include_str!("../experiments/round3/scaling/Strip.xdl");
    let e = rejected(&strip.replace("phase_q", "pos"), "E_NAME", "pos");
    assert!(e.message.contains("pos_data"), "{e:?}");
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

#[cfg(not(feature = "experimental-local-types"))]
#[test]
fn default_front_end_still_stops_at_the_colon() {
    for annotation in ["uint[W]", "bit"] {
        rejected(&module(&format!("v: {annotation} = 0")), "E_SYNTAX", ":");
    }
}

#[cfg(feature = "experimental-local-types")]
mod experimental {
    use super::*;
    use std::collections::BTreeMap;
    use xdl::{
        ir::{Role, Type},
        project::Project,
    };

    #[test]
    fn constants_and_nested_branches_get_the_same_type_as_at_a_destination() {
        let text = module("v: uint[W + 1 - 1] = cond ? 0 : cond ? 1_27 : 255");
        for width in [8usize, 9, 65, 129] {
            let params = BTreeMap::from([("W".into(), width.into())]);
            let d = compile("local.xdl", &text, &params).unwrap();
            let v = d.signals.iter().find(|s| s.name == "v").unwrap();
            let Role::Let { bind } = v.role else {
                panic!("not a combinational local")
            };
            assert_eq!(v.ty, Type::Uint(width));
            assert_eq!(d.nodes[bind].ty, v.ty);
            assert!(d.memories.is_empty() && d.domains.is_empty());
            assert_eq!(d.nodes.iter().filter(|x| x.ty == v.ty).count(), 6);
        }
        let bit = "module B(out q:bit) { let v: bit = 1 drive q=v }";
        compile("local.xdl", bit, &Default::default()).unwrap();
    }

    #[test]
    fn annotations_do_not_truncate_convert_or_type_binary_operands() {
        for (input, code, token) in [
            ("v: uint[8] = 255 +% 1", "E_TYPE", "+%"),
            ("v: uint[8] = (1 == 2) ? 1 : 0", "E_TYPE", "=="),
            ("v: uint[W] = cond ? 0 : cond ? 1 : 256", "E_RANGE", "256"),
            ("v: uint[W] = 128u8", "E_SYNTAX", "128u8"),
            ("v: bit = 2", "E_RANGE", "2"),
            ("v: uint[1] = cond", "E_TYPE", "cond"),
            ("v: uint[0] = 0", "E_RANGE", "0"),
            ("v: uint[cond] = 0", "E_CONST", "cond"),
            ("v: uint[W] = v", "E_NAME", "v"),
            ("v: clock = 0", "E_SYNTAX", "clock"),
            ("v: reset = 0", "E_SYNTAX", "reset"),
        ] {
            rejected(&module(input), code, token);
        }
        let wide = "module M(in a:uint[8], out q:uint[8]) { let v:uint[8]=a +& 1 drive q=v }";
        rejected(wide, "E_TYPE", "+&");
        rejected(&wide.replace("a +& 1", "slice(a, 6, 0)"), "E_TYPE", "slice");
        for keyword in ["inst", "port"] {
            rejected(
                &module("v: uint[8] = 0").replace("let", keyword),
                "E_SYNTAX",
                ":",
            );
        }
    }

    #[test]
    fn typed_locals_still_belong_to_their_clock_domain_in_both_orders() {
        let bridge = include_str!("../examples/storage/event.xdl");
        for (at, reference) in [("sync src {", "link.valid"), ("sync dst {", "link.ready")] {
            let text = bridge
                .replace(at, &format!("{at}\n        let pulse: bit = 0"))
                .replace(reference, "pulse");
            rejected(&text, "E_CDC", "pulse");
        }
    }

    #[test]
    fn changing_width_then_repairing_a_stale_local_preserves_the_last_good_build() {
        let mut project = Project::default();
        let text = module("v: uint[W] = cond ? 0 : 255");
        let source = BTreeMap::from([("local.xdl".into(), text.clone())]);
        let stale =
            BTreeMap::from([("local.xdl".into(), text.replace("v: uint[W]", "v: uint[8]"))]);
        for w in [8u32, 9, 8] {
            let params = BTreeMap::from([("W".into(), w.into())]);
            let warm = project.build(&source, "local.xdl", &params).unwrap();
            let cold = Project::default()
                .build(&source, "local.xdl", &params)
                .unwrap();
            assert_eq!(warm.dump(), cold.dump());
            assert_eq!(warm.netmap(true).unwrap(), cold.netmap(true).unwrap());
            for target in ["sv", "v", "rtlil", "gates"] {
                assert_eq!(
                    warm.rtl(target, true, false).unwrap(),
                    cold.rtl(target, true, false).unwrap()
                );
            }
            if w == 9 {
                let bad = |p: &mut Project| p.build(&stale, "local.xdl", &params).unwrap_err();
                let failure = bad(&mut project);
                assert_eq!(failure.code, "E_TYPE");
                assert!(failure.message.contains("expected Uint(9), got Uint(8)"));
                assert_eq!(
                    format!("{failure:?}"),
                    format!("{:?}", bad(&mut Project::default()))
                );
                let restored = project.build(&source, "local.xdl", &params).unwrap();
                assert!(restored.rebuilt.is_empty());
                assert_eq!(warm.dump(), restored.dump());
            }
        }
    }
}
