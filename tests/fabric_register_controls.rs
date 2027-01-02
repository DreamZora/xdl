//! Inspect actual control nets as well as normalized mode keys. No LUT is
//! available in the fixture, so a false hold cannot survive as a logic cone.
use std::collections::BTreeSet;
use xumi::{
    fabric::{description::compile, synth::alternatives, Circuit, Device, Site},
    ir::Design,
};

const PART: &str = include_str!("../experiments/stage190/reset/controls/device.toml");
const CAPTURE: &str = include_str!("../experiments/stage190/reset/controls/capture.xum");
const RELEASE: &str = include_str!("../experiments/stage190/reset/controls/release.xum");

fn design(source: &str) -> Design {
    xumi::compile("control.xum", source, &Default::default()).unwrap()
}

fn direct(device: &Device, text: &str, kind: &str, reset: Option<&str>) {
    let choices = alternatives(&design(text), device).unwrap();
    let Circuit { cells } = &choices[0].1;
    let cell = |name: &str| cells.iter().find(|c| c.name == name).unwrap();
    let reg = cell("held");
    assert_eq!(reg.kind, kind);
    assert_eq!(cells.len(), 5 + usize::from(reset.is_some()));
    assert_eq!(reg.inputs.len(), 3 + usize::from(reset.is_some()));
    for (pin, port) in [("D", "d"), ("CLK", "clk"), ("EN", "en")] {
        assert_eq!(reg.inputs[pin], cell(port).outputs["O"]);
    }
    if let Some(pin) = reset {
        assert_eq!(reg.inputs[pin], cell("rst").outputs["O"]);
    }
    assert_eq!(reg.outputs["Q"], cell("q").inputs["I"]);
}

#[test]
fn dedicated_inputs_follow_the_selected_update_not_the_mux_spelling() {
    let data = compile(PART).unwrap();
    let sync = "sdff_high_0_ce_high";
    let asynchronous = "adff_low_1_ce_low_falling";
    for text in [
        CAPTURE.to_string(),
        CAPTURE.replace("en ? d : held", "!en ? held : d"),
        CAPTURE.replace(
            "next held = en ? d : held",
            "let update = en ? d : held\n        next held = update",
        ),
    ] {
        direct(&data.device, &text, sync, Some("SRST"));
    }
    for text in [
        RELEASE.to_string(),
        RELEASE.replace("!en ? d : held", "en ? held : d"),
        RELEASE.replace(
            "next held = !en",
            "let take = !en\n        next held = take",
        ),
    ] {
        direct(&data.device, &text, asynchronous, Some("ARST"));
    }
    for text in [
        RELEASE.replace("!en ? d : held", "en ? d : held"),
        RELEASE.replace("!en ? d : held", "!en ? d : en"),
        RELEASE.replace("falling(clk)", "rising(clk)"),
        RELEASE.replace("low(rst)", "high(rst)"),
        CAPTURE.replace("en ? d : held", "en ? d : !held"),
        CAPTURE.replace("reg held: bit = 0", "reg held: bit = 1"),
    ] {
        assert!(
            alternatives(&design(&text), &data.device).is_err(),
            "{text}"
        );
    }
    direct(&data.device, CAPTURE, sync, Some("SRST"));
}

#[test]
fn enable_only_keeps_an_ordinary_multiplexer_candidate_when_available() {
    let text = "module retain(in clk: clock, in en: bit @p, in d: bit @p, out q: bit @p) {
        domain p = rising(clk) reset none
        sync p {
            reg held: bit
            next held = en ? d : held
            drive q = held
        }
    }";
    // Supply only the cell kinds for this mapping test, not a physical layout.
    let mut device = compile(PART).unwrap().device;
    device.sites.push(Site {
        kind: "dff_ce_high".into(),
        ..Site::default()
    });
    direct(&device, text, "dff_ce_high", None);
    let other = text.replace(
        "next held = en ? d : held",
        "reg other: bit\n            next other = d\n            next held = en ? d : other",
    );
    assert!(alternatives(&design(&other), &device).is_err());

    device.sites.push(Site {
        kind: "dff".into(),
        ..Site::default()
    });
    device.sites.push(Site {
        kind: "lut".into(),
        params: vec![vec![1]; 8],
        ..Site::default()
    });
    let regular = |c: &Circuit| {
        c.cells.iter().any(|s| s.kind == "dff") && c.cells.iter().any(|s| s.kind == "lut")
    };
    let choices = alternatives(&design(text), &device).unwrap();
    assert!(choices.iter().any(|(_, c)| regular(c)));
    assert!(choices
        .iter()
        .any(|(_, c)| c.cells.iter().any(|s| s.kind == "dff_ce_high")));
    let sync = alternatives(&design(CAPTURE), &device).unwrap();
    assert!(sync.iter().any(|(_, c)| regular(c)));
    let wrong_hold = alternatives(&design(&other), &device).unwrap();
    assert!(wrong_hold
        .iter()
        .all(|(_, c)| c.cells.iter().all(|s| !s.inputs.contains_key("EN"))));
}

#[test]
fn declaration_errors_are_not_implicit_control_defaults() {
    let priority = "priority = \"reset\"";
    let polarity = "active_high=true, value=false";
    for (from, to, reason) in [
        (priority, "", "priority"),
        (priority, "priority = \"enable\"", "priority"),
        ("pin=\"gate\"", "pin=\"word\"", "duplicate pin"),
        (polarity, "active_high=true", "value"),
        (polarity, "value=false", "active_high"),
        (
            "sync_reset =",
            "async_reset = {pin=\"async\", active_high=true, value=false}\nsync_reset =",
            "cannot combine",
        ),
        (
            "bit=5,value=false",
            "bit=5,value=true",
            "distinguishing selector",
        ),
        (
            "negative.removal.force",
            "negative.removal.gate",
            "timing pin",
        ),
        (
            "positive.setup = {word=15",
            "positive.setup = {tick=15",
            "timing pin",
        ),
    ] {
        let bad = PART.replacen(from, to, 1);
        assert_ne!(bad, PART);
        let error = compile(&bad).unwrap_err();
        assert!(error.contains(reason), "{from}: {error}");
    }
    let original = compile(PART).unwrap();
    assert_eq!(
        original.bindings["modes"]["positive"]["ports"]["SRST"],
        "force"
    );
    assert_eq!(
        original.bindings["modes"]["negative"]["ports"]["ARST"],
        "force"
    );
}

#[test]
fn a_conditional_inversion_needs_only_one_fixed_xor_without_enable_sites() {
    let text = "module flip(in clk: clock, in en: bit @p, out q: bit @p) {
        domain p = rising(clk) reset none
        sync p {
            reg held: bit
            next held = en ? !held : held
            drive q = held
        }
    }";
    let mut device = compile(PART).unwrap().device;
    device.sites.retain(|s| !s.kind.contains("_ce_"));
    for kind in ["dff", "truth:0110"] {
        device.sites.push(Site {
            kind: kind.into(),
            ..Site::default()
        });
    }
    for update in ["en ? !held : held", "!en ? held : !held", "en ^ held"] {
        let source = text.replace("en ? !held : held", update);
        let choices = alternatives(&design(&source), &device).unwrap();
        let cells = &choices[0].1.cells;
        assert_eq!(cells.len(), 5);
        let reg = cells.iter().find(|c| c.name == "held").unwrap();
        let en = cells.iter().find(|c| c.name == "en").unwrap();
        let gate = cells.iter().find(|c| c.kind == "truth:0110").unwrap();
        assert_eq!(reg.kind, "dff");
        assert_eq!(reg.inputs["D"], gate.outputs["O"]);
        assert_eq!(
            [gate.inputs["I0"], gate.inputs["I1"]],
            [en.outputs["O"], reg.outputs["Q"]]
        );
    }
}

#[test]
fn only_live_requests_consume_matching_enables_and_original_choices_stay_first() {
    let text = "module compete(in clk: clock, in en: bit @p, in d: uint[4] @p, out q: uint[4] @p) {
        domain p = rising(clk) reset none
        sync p {
            reg unused: bit
            reg bank: uint[4]
            next unused = en ? bit_at(d, 0) : unused
            next bank = en ? d : bank
            drive q = bank
        }
    }";
    let mut device = compile(PART).unwrap().device;
    let enable = Site {
        kind: "dff_ce_high".into(),
        ..Site::default()
    };
    for _ in 0..4 {
        device.sites.push(enable.clone());
        device.sites.push(Site {
            kind: "dff".into(),
            ..Site::default()
        });
        device.sites.push(Site {
            kind: "lut".into(),
            params: vec![vec![1]; 8],
            ..Site::default()
        });
    }
    let source = design(text);
    let complete = alternatives(&source, &device).unwrap();
    assert!(complete.first().unwrap().0.ends_with("-control-pins"));
    assert!(complete
        .iter()
        .any(|(label, _)| !label.ends_with("-control-pins")));
    assert!(complete.iter().all(|(label, _)| !label.contains("-mixed-")));
    device.sites.retain(|s| s.kind != enable.kind);
    device.sites.extend([enable.clone(), enable]);
    let scarce = alternatives(&source, &device).unwrap();
    assert!(scarce.starts_with(&complete));
    let mut seen = BTreeSet::new();
    for (label, circuit) in &scarce[complete.len()..] {
        assert!(label.contains("-mixed-"));
        let mut bits: Vec<_> = circuit
            .cells
            .iter()
            .filter(|c| c.inputs.contains_key("EN"))
            .map(|c| c.name.as_str())
            .collect();
        bits.sort_unstable();
        seen.insert(bits);
        assert!(circuit.cells.iter().all(|c| c.name != "unused"));
    }
    assert_eq!(
        seen,
        BTreeSet::from([vec!["bank[0]", "bank[1]"], vec!["bank[2]", "bank[3]"]])
    );
}

#[test]
fn a_spare_enable_does_not_hide_the_data_toggle_or_change_its_polarity() {
    let mut device = compile(PART).unwrap().device;
    for kind in [
        "dff",
        "dff_ce_high",
        "dff_ce_low",
        "truth:10",
        "truth:0110",
        "truth:1001",
    ] {
        device.sites.push(Site {
            kind: kind.into(),
            ..Site::default()
        });
    }
    let text = "module retain(in clk: clock, in en: bit @p, in d: bit @p, out q: bit @p) {
        domain p = rising(clk) reset none
        sync p {
            reg held: bit
            next held = en ? !held : held
            drive q = held
        }
    }";
    for (expr, gate, dedicated) in [
        ("en ? !held : held", "truth:0110", "dff_ce_high"),
        ("!en ? held : !held", "truth:0110", "dff_ce_high"),
        ("en ? held : !held", "truth:1001", "dff_ce_low"),
        ("!en ? !held : held", "truth:1001", "dff_ce_low"),
    ] {
        let source = text.replace("en ? !held : held", expr);
        let choices = alternatives(&design(&source), &device).unwrap();
        assert!(choices[0].1.cells.iter().any(|c| c.kind == dedicated));
        let (_, folded) = choices
            .iter()
            .find(|(label, _)| label.ends_with("-toggle"))
            .unwrap();
        let cell = |name: &str| folded.cells.iter().find(|c| c.name == name).unwrap();
        let op = folded.cells.iter().find(|c| c.kind == gate).unwrap();
        assert_eq!(cell("held").kind, "dff");
        assert_eq!(cell("held").inputs["D"], op.outputs["O"]);
        assert_eq!(op.inputs["I0"], cell("en").outputs["O"]);
        assert_eq!(op.inputs["I1"], cell("held").outputs["Q"]);
    }
    let other = text.replace("!held", "!d");
    let reset = CAPTURE.replace("en ? d : held", "en ? !held : held");
    for source in [other, reset] {
        let choices = alternatives(&design(&source), &device).unwrap();
        assert!(choices.iter().all(|(label, _)| !label.contains("-toggle")));
    }
}
