use std::collections::BTreeMap;
use xumi::{compile, dump};

const ADDER: &str = include_str!("../examples/adder/next.xum");

#[test]
fn wide_and_narrow_operands_are_not_host_integers() {
    for w in [1usize, 65, 257] {
        let d = compile(
            "adder.xum",
            ADDER,
            &BTreeMap::from([("W".into(), w.into())]),
        )
        .unwrap();
        let ir = dump(&d);
        let wide = &ir["nodes"][ir["signals"]["wide"]["bind"].as_u64().unwrap() as usize];
        assert_eq!(wide["op"], "+&");
        assert_eq!(wide["width"], w + 1);
        assert_eq!(wide["at"]["line"], 5);
        assert_eq!(ir["signals"]["carry"]["type"], "bit");
        assert_eq!(ir["signals"]["sum_out"]["type"], format!("uint[{w}]"));
        assert_eq!(ir["signals"]["a"]["bits"]["high"], w - 1);
        for (id, node) in ir["nodes"].as_array().unwrap().iter().enumerate() {
            for arg in node["args"].as_array().unwrap() {
                assert!((arg.as_u64().unwrap() as usize) < id);
            }
        }
    }
    let big = "340282366920938463463374607431768211456";
    let src = format!("module Full(out y: uint[129]) {{ drive y = {big} }}");
    let d = compile("full.xum", &src, &BTreeMap::new()).unwrap();
    assert_eq!(dump(&d)["nodes"][0]["value"].to_string(), big);
}

#[test]
fn malformed_graphs_never_reach_rtl() {
    for (before, after, code) in [
        ("a +& b", "a +% b", "E_RANGE"),
        ("a +& b", "a +& cin", "E_TYPE"),
        ("a +& b", "a +& 256", "E_RANGE"),
        ("a +& b", "a + b", "E_CONST"),
        ("a +& b", "a +& sum_out", "E_NAME"),
        ("uint[W], in b", "uint[0], in b", "E_RANGE"),
        ("drive carry", "drive carry = 0 drive carry", "E_DUP"),
        ("drive carry = bit_at(total, W)", "", "E_MISSING"),
        ("bit_at(total, W)", "slice(total, W, W)", "E_TYPE"),
    ] {
        let e = compile("a", &ADDER.replace(before, after), &BTreeMap::new()).unwrap_err();
        assert_eq!(e.code, code, "{after}: {e:?}");
    }
}
