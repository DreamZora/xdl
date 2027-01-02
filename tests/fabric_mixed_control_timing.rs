//! The only register with an enable cannot reach the feedback LUT.
//! Hand-derived bytes and per-path budgets: stage190/reset/mixed/README.md.
use serde_json::{json, Value};
use xumi::fabric::{
    description::{self, Description},
    pir::{Delivery, Synthesis},
    profile::Profile,
    PinMap,
};

const SOURCE: &str = include_str!("../experiments/stage190/reset/mixed/mixed.xum");
const DEVICE: &str = include_str!("../experiments/stage190/reset/mixed/device.toml");
const PINS: &str = include_str!("../experiments/stage190/reset/mixed/pins.json");

fn run(device: &Description, source: &str, profile: Profile) -> Result<Delivery, String> {
    let board: Value = serde_json::from_str(PINS).unwrap();
    let pins: PinMap = serde_json::from_value(board["pins"].clone()).unwrap();
    let top = xumi::compile_with_timing("mixed.xum", source, &Default::default(), &[]).unwrap();
    Synthesis {
        design: &top.design,
        timing: &top.timing,
    }
    .run(device, &pins, 1, Some(profile))
}

fn check_wiring(delivery: &Delivery) {
    let cells = &delivery.circuit.cells;
    let cell = |name: &str| cells.iter().find(|c| c.name == name).unwrap();
    let (toggle, saved) = (cell("toggle"), cell("saved"));
    let lut = cells.iter().find(|c| c.kind == "lut").unwrap();
    assert_eq!(cells.len(), 9);
    assert_eq!(toggle.kind, "sdff_high_0");
    assert_eq!(saved.kind, "sdff_high_0_ce_high");
    for (ff, port) in [(toggle, "p"), (saved, "q")] {
        assert_eq!(ff.inputs["CLK"], cell("clk").outputs["O"]);
        assert_eq!(ff.inputs["SRST"], cell("rst").outputs["O"]);
        assert_eq!(ff.outputs["Q"], cell(port).inputs["I"]);
    }
    assert!(!toggle.inputs.contains_key("EN"));
    assert_eq!(toggle.inputs["D"], lut.outputs["O"]);
    assert_eq!(lut.inputs["I0"], cell("en").outputs["O"]);
    assert_eq!(lut.inputs["I1"], toggle.outputs["Q"]);
    assert_eq!(lut.params, [0, 1, 1, 0]);
    assert_eq!(saved.inputs["EN"], cell("en").outputs["O"]);
    assert_eq!(saved.inputs["D"], cell("d").outputs["O"]);
}

fn check_paths(delivery: &Delivery, thin: bool) {
    check_wiring(delivery);
    assert_eq!(delivery.image, [if thin { 0xd6 } else { 0xe6 }]);
    let report = &delivery.analysis["scenarios"];
    assert_eq!(report["status"], "met");
    assert_eq!(report["checks"], 40);
    let extra = if thin { 0 } else { 600 };
    for (corner, index) in [("slow", 0), ("fast", 1)] {
        let rows = report["corners"][corner]["checks"].as_array().unwrap();
        let paths = [
            ("toggle", "D", "toggle", [[953, 10], [958, 7]]),
            ("toggle", "D", "en", [[914, 25], [919, 22]]),
            ("saved", "D", "d", [[949, 14], [950, 13]]),
            ("saved", "EN", "en", [[200 + extra, 17], [246 + extra, 15]]),
            ("toggle", "SRST", "rst", [[938, 19], [940, 17]]),
            ("saved", "SRST", "rst", [[938, 19], [940, 17]]),
            ("p", "I", "toggle", [[937, 35], [941, 32]]),
            ("q", "I", "saved", [[937, 35], [941, 32]]),
        ];
        assert_eq!(rows.len(), paths.len() * 2 + 4);
        for (endpoint, pin, from, margins) in paths {
            for (check, expected) in ["setup", "hold"].into_iter().zip(margins[index]) {
                let row = rows
                    .iter()
                    .find(|r| {
                        r["endpoint"] == endpoint
                            && r["pin"] == pin
                            && r["check"] == check
                            && delivery.circuit.cells[r["path"]["from"].as_u64().unwrap() as usize]
                                .name
                                == from
                    })
                    .unwrap();
                assert_eq!(row["slack_ps"], expected.to_string(), "{row}");
                assert_eq!(row["clock"], "clk");
                assert_eq!(row["capture_rising"], true);
                assert_eq!(row["launch_rising"], true);
                if endpoint == "toggle" && pin == "D" {
                    let arc = &row["path"]["arcs"][1];
                    assert_eq!(arc["from"], if from == "en" { "I0" } else { "I1" });
                    assert_eq!(arc["to"], "O");
                }
            }
        }
        for endpoint in ["toggle", "saved"] {
            for (check, slack) in [("pulse_high", "378"), ("pulse_low", "568")] {
                assert!(rows.iter().any(|r| r["endpoint"] == endpoint
                    && r["pin"] == "CLK"
                    && r["check"] == check
                    && r["slack_ps"] == slack));
            }
        }
    }
}

#[test]
fn physical_enable_competition_is_independent_of_declaration_order_and_spelling() {
    let part = description::compile(DEVICE).unwrap();
    let reversed = SOURCE.replace(
        "reg toggle: bit = 0\n        reg saved: bit = 0",
        "reg saved: bit = 0\n        reg toggle: bit = 0",
    );
    let explicit = SOURCE.replace("en ? !toggle : toggle", "en ^ toggle");
    for source in [reversed, explicit] {
        assert_ne!(source, SOURCE);
        check_paths(&run(&part, &source, Profile::Area1).unwrap(), true);
    }
}

#[test]
fn profiles_reject_the_cheaper_control_route_when_late_or_incomplete() {
    let part = description::compile(DEVICE).unwrap();
    let late = description::compile(&DEVICE.replace("[3,744]", "[3,945]")).unwrap();
    let gap = description::compile(&DEVICE.replace("[3,744]", "{max=744}")).unwrap();
    for profile in Profile::ALL {
        let thin = matches!(profile, Profile::Area1 | Profile::Area2 | Profile::Area3);
        let baseline = run(&part, SOURCE, profile).unwrap();
        check_paths(&baseline, thin);
        let rows = baseline.optimization["candidates"].as_array().unwrap();
        for (tracks, area, timing) in [(2, "1/5", "4/5"), (6, "3/5", "1/5")] {
            let row = rows
                .iter()
                .find(|r| r["occupied"]["tracks"] == tracks)
                .unwrap();
            assert_eq!(row["rejected"], json!([]));
            assert_eq!(row["area"], area);
            assert_eq!(row["timing"], timing);
        }
        for (device, reason) in [(&late, "negative slack -1 ps"), (&gap, "(min)")] {
            let rerouted = run(device, SOURCE, profile).unwrap();
            check_paths(&rerouted, false);
            let rejected = rerouted.optimization["candidates"]
                .as_array()
                .unwrap()
                .iter()
                .find(|r| r["occupied"]["tracks"] == 2)
                .unwrap();
            assert!(
                rejected["rejected"].to_string().contains(reason),
                "{rejected}"
            );
            assert!(rejected["score"].is_null());
        }
        let restored = run(&part, SOURCE, profile).unwrap();
        assert_eq!(restored.image, baseline.image);
        assert_eq!(restored.analysis, baseline.analysis);
    }
}

#[test]
fn a_complete_data_input_cannot_mask_a_control_or_self_feedback_violation() {
    let both_late = DEVICE
        .replace("[3,744]", "[3,945]")
        .replace("[3,144]", "[3,945]");
    for (device, reason) in [
        (both_late, "negative slack -1 ps"),
        (
            DEVICE.replace("gate=5,", "gate=21,"),
            "negative slack -1 ps",
        ),
        (
            DEVICE.replace("plain.hold = {word=4", "plain.hold = {word=12"),
            "negative slack -1 ps",
        ),
        (DEVICE.replace("gate=5,", ""), "missing hold saved.EN"),
        (DEVICE.replace("[6,21]", "{max=21}"), "missing comb"),
        (
            DEVICE.replace("word=10, force=12", "word=10"),
            "missing setup toggle.SRST",
        ),
    ] {
        let part = description::compile(&device).unwrap();
        let error = run(&part, SOURCE, Profile::Balanced1).err().unwrap();
        assert!(
            error.contains("no eligible candidate") && error.contains(reason),
            "{error}"
        );
    }
}
