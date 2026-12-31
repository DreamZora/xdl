use xumi::{compile, dump};

const HIGH: &str = include_str!("../examples/clocks/high.xum");
const LOW: &str = include_str!("../examples/clocks/low.xum");
const PHASES: &str = include_str!("../examples/clocks/phases.xum");
const LEVEL: &str = include_str!("../examples/clocks/level.xum");

fn inspect(text: &str) -> serde_json::Value {
    dump(&compile("clock.xum", text, &Default::default()).unwrap())
}

fn reject(text: &str, code: &str) {
    let e = compile("clock.xum", text, &Default::default()).unwrap_err();
    assert_eq!(e.code, code, "{e:?} for {text}");
}

#[test]
fn latch_outputs_have_follow_roots_and_a_shared_gate() {
    for (source, high) in [(HIGH, true), (LOW, false)] {
        let ir = inspect(source);
        assert_eq!(ir["latch"]["gate"], "gate");
        assert_eq!(ir["latch"]["high"], high);
        assert_eq!(ir["latch"]["at"]["line"], 2);
        assert_eq!(ir["latch"]["at"]["column"], 11);
        let q = &ir["signals"]["q"];
        assert!(q.get("drive").is_none());
        assert_eq!(
            ir["nodes"][q["follow"].as_u64().unwrap() as usize]["signal"],
            "d"
        );
    }
    let text = HIGH
        .replace("gate: bit", "gate: clock")
        .replace("out q: bit", "out q: bit, out inv: bit")
        .replace("follow q = d", "let nd = !d follow q = d follow inv = nd");
    let ir = inspect(&text);
    assert!(ir["signals"]["inv"]["follow"].is_number());
    assert_eq!(ir["signals"]["gate"]["port_role"], "clock");
}

#[test]
fn latch_only_accepts_a_valid_gate_and_one_follow_per_output() {
    for (from, to, code) in [
        ("gate: bit", "gate: uint[1]", "E_CLOCK"),
        ("high(gate)", "high(q)", "E_CLOCK"),
        ("follow", "next", "E_SYNTAX"),
        ("follow", "drive", "E_SYNTAX"),
        ("follow q = d", "", "E_MISSING"),
        ("follow", "follow q = 0 follow", "E_DUP"),
        ("follow", "reg x: bit follow", "E_SYNTAX"),
        (
            "latch",
            "sync rising(gate) reset high(d) {} latch",
            "E_SYNTAX",
        ),
    ] {
        reject(&HIGH.replace(from, to), code);
    }
}

#[test]
fn reset_none_has_no_implicit_initialization_even_for_a_synchronizer() {
    let ir = inspect(PHASES);
    for (domain, reg, edge) in [("up", "first", "rising"), ("down", "second", "falling")] {
        assert_eq!(ir["domains"][domain]["edge"], edge);
        assert!(ir["domains"][domain].get("reset").unwrap().is_null());
        assert!(ir["signals"][reg].get("reset_value").is_none());
    }
    reject(&PHASES.replace("first: bit", "first: bit = 0"), "E_RESET");
    let pins = PHASES.replace("a: bit @up", "a: bit @async");
    reject(&pins, "E_CDC");
    let clean = pins.replace("next first = a", "sync_level clean = a next first = clean");
    let ir = inspect(&clean);
    for stage in ["xumi$clean$meta", "clean"] {
        assert_eq!(ir["signals"][stage]["domain"], "up");
        assert!(ir["signals"][stage].get("reset_value").is_none());
    }
    reject(&clean.replace("rising(clk)", "both(clk)"), "E_CDC");
    reject(&clean.replace("clean = a", "clean = first"), "E_CDC");
}

#[test]
fn asynchronous_resets_distinguish_direct_and_synchronized_release() {
    for (polarity, high) in [("high", true), ("low", false)] {
        for (mode, stages) in [("async", 0), ("async_sync", 2)] {
            let text = LEVEL.replace("async_sync low", &format!("{mode} {polarity}"));
            let ir = inspect(&text);
            let reset = &ir["domains"]["dst"]["reset"];
            assert_eq!(reset["mode"], mode);
            assert_eq!(reset["release_stages"], stages);
            assert_eq!(reset["active_high"], high);
            reject(
                &text.replace("falling(clk_dst)", "both(clk_dst)"),
                "E_RESET",
            );
        }
    }
    let shared = LEVEL.replace("sync high(rst_src)", "async_sync low(rst_dst_n)");
    inspect(&shared);
    reject(
        &shared.replace("falling(clk_dst)", "rising(clk_src)"),
        "E_RESET",
    );
    reject(
        &shared.replacen("low(rst_dst_n)", "high(rst_dst_n)", 1),
        "E_RESET",
    );
    reject(&shared.replace("async_sync", "async"), "E_RESET");
}

#[test]
fn two_phases_require_separate_state_and_explicit_ownership() {
    for (from, to) in [
        ("next second", "next first"),
        ("second = b", "second = first"),
        ("second = b", "second = a ? b : second"),
    ] {
        let text = PHASES.replace(from, to);
        let err = compile("phases", &text, &Default::default()).unwrap_err();
        assert_eq!(err.code, "E_CDC");
        assert!(err.message.contains("up") && err.message.contains("down"));
        assert_eq!(err.at.line, 16);
    }
    let shorthand = include_str!("../examples/clocks/rising.xum");
    reject(
        &shorthand.replace("in clk", "in extra: clock, in clk"),
        "E_DOMAIN",
    );
}

#[test]
fn illegal_alias_reports_both_domains_in_either_order() {
    for src in [
        LEVEL,
        include_str!("../experiments/stage6b/fixtures/level_reversed.xum"),
    ] {
        let with_alias = src.replace("next held", "let temp = held next held");
        for access in [
            "drive seen_out = temp",
            "let other = !temp drive seen_out = other",
        ] {
            let bad = with_alias.replace("drive seen_out = sampled", access);
            let err = compile("bridge", &bad, &Default::default()).unwrap_err();
            assert_eq!(err.code, "E_CDC");
            assert!(err
                .message
                .contains("temp belongs to src, accessed from dst"));
        }
        reject(
            &with_alias.replace("let temp = held", "let early = temp let temp = held"),
            "E_NAME",
        );
    }
}
