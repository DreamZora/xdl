//! Width and type decisions are local to a hardware input, including a mux select.
use std::collections::BTreeMap;
use xumi::{
    compile,
    ir::{Op, Type},
    sim::Interpreter,
};

const CONDITION: &str = include_str!("../experiments/stage44b/Condition.xum");

#[test]
fn nested_select_is_always_bit_even_with_a_wide_result() {
    for (select, expected) in [
        ("s ? 1 : 0", [2u8, 7]),
        ("s ? 0 : s ? 0 : 1", [7, 2]),
        ("(s ? 0 : 1) ? 1 : 0", [7, 2]),
        ("!(s ? 1 : 0)", [7, 2]),
    ] {
        let source = CONDITION.replace("s ? 1 : 0", select);
        let d = compile("Condition.xum", &source, &Default::default()).unwrap();
        for node in &d.nodes {
            if let Op::Mux(sel, yes, no) = node.op {
                assert_eq!(d.nodes[sel].ty, Type::Bit);
                assert_eq!(d.nodes[yes].ty, node.ty);
                assert_eq!(d.nodes[no].ty, node.ty);
            }
        }
        let mut sim = Interpreter::new(&d).unwrap();
        for (s, q) in expected.into_iter().enumerate() {
            let inputs = BTreeMap::from([("s".into(), s.into())]);
            assert_eq!(sim.step(&inputs).unwrap().after["q"], q.into());
        }
    }
}

#[test]
fn select_context_does_not_convert_vectors_or_size_binary_operands() {
    for (select, code, token) in [
        ("s ? 2 : 0", "E_RANGE", "2"),
        ("s ? 1 : s ? 0 : 3", "E_RANGE", "3"),
        ("s ? slice(s,0,0) : 0", "E_TYPE", "?"),
        ("1 == 0", "E_TYPE", "=="),
        ("1 +% 0", "E_TYPE", "+%"),
    ] {
        let source = CONDITION.replace("s ? 1 : 0", select);
        let e = compile("Condition.xum", &source, &Default::default()).unwrap_err();
        assert_eq!(e.code, code, "{e:?}");
        let line = source.lines().nth(e.at.line - 1).unwrap();
        assert_eq!(&line[e.at.column - 1..e.at.end_column - 1], token);
    }
}

const CLOCK_WIDTH: &str = include_str!("../experiments/stage44b/ClockWidth.xum");
const PARENT: &str = include_str!("../experiments/stage44b/Parent.xum");
const LEAF: &str = include_str!("../experiments/stage44b/Leaf.xum");

#[test]
fn signal_widths_are_not_data_crossings() {
    for domain in ["@up", "@down"] {
        for expression in ["n", "bits(n)", "1 + n", "exact_div(n,2)"] {
            let source = CLOCK_WIDTH
                .replace("@up", domain)
                .replace("uint[n]", &format!("uint[{expression}]"));
            let e = compile("ClockWidth.xum", &source, &Default::default()).unwrap_err();
            assert_eq!(e.code, "E_CONST", "{e:?}");
            let line = source.lines().nth(e.at.line - 1).unwrap();
            assert_eq!(&line[e.at.column - 1..e.at.end_column - 1], "n");
        }
    }
    let crossing = CLOCK_WIDTH
        .replace("uint[n]", "uint[2]")
        .replace("bit_at(count,0)", "n");
    let e = compile("ClockWidth.xum", &crossing, &Default::default()).unwrap_err();
    assert_eq!(e.code, "E_CDC");
}

#[test]
fn caller_constant_errors_retain_the_inner_token_and_child_context() {
    let mut project = xumi::project::Project::default();
    let sources = |expr: &str| {
        BTreeMap::from([
            ("Parent.xum".to_owned(), PARENT.replace("1 + n", expr)),
            ("Leaf.xum".to_owned(), LEAF.to_owned()),
        ])
    };
    let params = Default::default();
    let valid = sources("1 + 1");
    let first = project.build(&valid, "Parent.xum", &params).unwrap();
    for (expr, token) in [
        ("1 + n", "n"),
        ("1 + exact_div(3,2)", "exact_div"),
        ("bits(1 + missing)", "missing"),
    ] {
        let files = sources(expr);
        let e = project.build(&files, "Parent.xum", &params).unwrap_err();
        assert_eq!(e.code, "E_CONST", "{e:?}");
        assert_eq!(e.source.as_deref(), Some("Parent.xum"));
        assert_eq!(
            e.context.as_ref().unwrap().instance.as_deref(),
            Some("Parent.u")
        );
        assert!(e.message.contains("u.W"));
        assert!(!e.message.contains("outside sync"), "{e:?}");
        let line = files["Parent.xum"].lines().nth(e.at.line - 1).unwrap();
        assert_eq!(&line[e.at.column - 1..e.at.end_column - 1], token);
    }
    let restored = project.build(&valid, "Parent.xum", &params).unwrap();
    assert!(restored.rebuilt.is_empty());
    assert_eq!(restored.dump(), first.dump());
}

#[test]
fn natural_arithmetic_is_exact_from_parameter_to_constraint_and_data_pin() {
    use num_bigint::BigUint;
    let source = "module Size[N:pos=1, W:pos=bits(N-1)](out q:uint[W])
        where W == bits(N-1) where N > 0 where exact_div(N*2,2) == N {
            drive q = exact_div((N-1)*2,2)
        }";
    let large = BigUint::from(1u8) << 129usize;
    for (n, width) in [
        (1u8.into(), 1),
        (2u8.into(), 1),
        (3u8.into(), 2),
        (large.clone(), 129),
        (large + 1u8, 130),
    ] {
        let parameters = BTreeMap::from([("N".to_owned(), n.clone())]);
        let d = compile("Size.xum", source, &parameters).unwrap();
        assert_eq!(d.nodes.len(), 1);
        assert_eq!(d.nodes[0].ty, Type::Uint(width));
        assert_eq!(d.parameters["W"], width.into());
        let mut sim = Interpreter::new(&d).unwrap();
        assert_eq!(sim.step(&Default::default()).unwrap().after["q"], n - 1u8);
    }
    let invalid = BTreeMap::from([("W".to_owned(), 2u8.into())]);
    let error = compile("Size.xum", source, &invalid).unwrap_err();
    assert_eq!(error.code, "E_CONSTRAINT");
    assert!(error.message.contains("2 == 1"));
    for (replace, code) in [
        ("unknown", "E_NAME"),
        ("bits(N,2)", "E_CALL"),
        ("exact_div(N,0)", "E_DIV"),
        ("N - 2", "E_CONST"),
        ("0", "E_PARAM"),
    ] {
        let bad = source.replacen("bits(N-1)", replace, 1);
        let error = compile("Size.xum", &bad, &Default::default()).unwrap_err();
        assert_eq!(error.code, code, "{error:?}");
    }
}
