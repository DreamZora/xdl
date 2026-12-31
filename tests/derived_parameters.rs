//! Signature constants exist once per specialization, never as extra knobs.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::{compile, ir::Type, sim::Interpreter, syntax};

const PAGE: &str = "module Page[N:pos=13,W:pos=32,
    const BYTES=W/8, const DEPTH=$ceil_div(N,BYTES), const AW=$uint_bits(DEPTH-1)
](out count:uint[$uint_bits(DEPTH)],out last:uint[AW]) where DEPTH > 0 {
    const TOP=DEPTH-1
    drive count=DEPTH
    drive last=TOP
}";

#[test]
fn derived_sizes_are_private_and_recomputed_after_overrides() {
    for (n, depth, aw) in [(1u32, 1u32, 1), (13, 4, 2), (32, 8, 3), (33, 9, 4)] {
        let params = BTreeMap::from([("N".to_string(), n.into())]);
        let d = compile("p", PAGE, &params).unwrap();
        assert_eq!(d.parameters.len(), 2);
        assert_eq!(d.signals[1].ty, Type::Uint(aw));
        let after = Interpreter::new(&d)
            .unwrap()
            .step(&BTreeMap::new())
            .unwrap()
            .after;
        assert_eq!(after["count"], depth.into());
        assert_eq!(after["last"], (depth - 1).into());
    }
    let err = compile(
        "p",
        PAGE,
        &BTreeMap::from([("DEPTH".into(), BigUint::from(4u8))]),
    )
    .unwrap_err();
    assert_eq!((err.code, err.at.line), ("E_PARAM", 2));
    assert!(err.message.contains("derived constant DEPTH"));
}

#[test]
fn defaults_order_and_scope_are_still_checked() {
    for (text, code) in [
        (PAGE.replace("BYTES=W/8", "BYTES=DEPTH"), "E_NAME"),
        (PAGE.replace("BYTES=W/8", "N=W/8"), "E_DUP"),
        (
            PAGE.replace("where DEPTH > 0", "@verified(DEPTH == 4)"),
            "E_VERIFIED",
        ),
        (PAGE.replace("uint[AW]", "uint[TOP]"), "E_NAME"),
        (PAGE.replace("const AW", "AW:pos"), "E_SYNTAX"),
    ] {
        assert_eq!(
            compile("p", &text, &BTreeMap::new()).unwrap_err().code,
            code
        );
    }
    let d = compile(
        "p",
        "module Zero[const N=0](out x:uint[$uint_bits(N)]){const fn=1 drive x=N}",
        &BTreeMap::new(),
    )
    .unwrap();
    assert!(d.parameters.is_empty());
    assert_eq!(d.signals[0].ty, Type::Uint(1));
    let old = syntax::parse("module T[nat:pos=1, type:pos=1](in bool:bit) { const fn=1 }").unwrap();
    assert_eq!(old.constants[0].0.text, "fn");
}
