use std::collections::BTreeMap;
use xdl::{
    compile, dump,
    timing::{Frequency, PrimaryClock},
};

const SRC: &str = include_str!("../examples/blink/next.xdl");

#[test]
fn stable_clock_identity_and_priority() {
    let before = compile("b.xdl", SRC, &BTreeMap::new()).unwrap();
    let after = compile("b.xdl", &format!("// moved\n\n{SRC}"), &BTreeMap::new()).unwrap();
    let freq = Frequency::new(
        num_rational::BigRational::from_integer(50.into()),
        "MHz",
        before.at,
    )
    .unwrap();
    let a = PrimaryClock::bind(&before, "clk", freq.period(), before.at).unwrap();
    let b = PrimaryClock::bind(&after, "clk", freq.period(), after.at).unwrap();
    assert_eq!(a.target, b.target);
    assert_eq!(a.declared_at.line + 2, b.declared_at.line);
    assert!(PrimaryClock::bind(&before, "tick", freq.period(), before.at).is_err());
    let d = dump(&before);
    assert_eq!(
        d["domains"]["default"]["reset"]["priority"],
        "before_update"
    );
    assert_eq!(d["signals"]["clk"]["port_role"], "clock");
    assert_eq!(d["signals"]["rst"]["port_role"], "reset");
    assert_eq!(d["signals"]["led"]["domain"], "default");
    assert_eq!(d["signals"]["count"]["width"], 25);
}

#[test]
fn rejects_invalid_controls_and_resets() {
    for (from, to, code) in [
        ("rising(clk)", "rising(rst)", "E_CLOCK"),
        ("high(rst)", "high(clk)", "E_CLOCK"),
        ("bit = 0", "bit = 2", "E_RANGE"),
        ("bit = 0", "bit", "E_RESET"),
        ("drive led = lit", "drive led = rst", "E_RESET"),
        ("drive led = lit", "drive led = clk", "E_CLOCK"),
        ("rising(clk)", "both(clk)", "E_TARGET"),
        ("next lit", "next lit = 1 next lit", "E_DUP"),
    ] {
        assert_eq!(
            compile("b", &SRC.replace(from, to), &BTreeMap::new())
                .unwrap_err()
                .code,
            code,
            "{to}"
        );
    }
}
