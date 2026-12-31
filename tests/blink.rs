use std::collections::BTreeMap;
use xumi::{
    compile, dump,
    timing::{Frequency, PrimaryClock},
};

const SRC: &str = include_str!("../examples/blink/next.xum");

#[test]
fn stable_clock_identity_and_priority() {
    let before = compile("b.xum", SRC, &BTreeMap::new()).unwrap();
    let after = compile("b.xum", &format!("// moved\n\n{SRC}"), &BTreeMap::new()).unwrap();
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

#[test]
fn both_is_an_ir_trigger_with_no_default_rtl_mapping() {
    let src = SRC.replace("rising(clk)", "both(clk)");
    let design = compile("blink", &src, &BTreeMap::new()).unwrap();
    assert_eq!(dump(&design)["domains"]["default"]["edge"], "both");
    for target in ["sv", "v"] {
        let error = xumi::rtl::emit(&design, target, true).unwrap_err();
        assert_eq!(error.code, "E_TARGET");
    }
}
