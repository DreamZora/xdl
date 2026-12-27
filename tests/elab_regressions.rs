//! Width and type decisions are local to a hardware input, including a mux select.
use std::collections::BTreeMap;
use xdl::{
    compile,
    ir::{Op, Type},
    sim::Interpreter,
};

const CONDITION: &str = include_str!("../experiments/stage44b/Condition.xdl");

#[test]
fn nested_select_is_always_bit_even_with_a_wide_result() {
    for (select, expected) in [
        ("s ? 1 : 0", [2u8, 7]),
        ("s ? 0 : s ? 0 : 1", [7, 2]),
        ("(s ? 0 : 1) ? 1 : 0", [7, 2]),
        ("!(s ? 1 : 0)", [7, 2]),
    ] {
        let source = CONDITION.replace("s ? 1 : 0", select);
        let d = compile("Condition.xdl", &source, &Default::default()).unwrap();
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
        let e = compile("Condition.xdl", &source, &Default::default()).unwrap_err();
        assert_eq!(e.code, code, "{e:?}");
        let line = source.lines().nth(e.at.line - 1).unwrap();
        assert_eq!(&line[e.at.column - 1..e.at.end_column - 1], token);
    }
}
