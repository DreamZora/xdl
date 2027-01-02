//! A two-bit adder feeds a one-bit adder over a selectable carry wire.
//! Independent path sums and expected image bytes: stage187/adder_timing.
use serde_json::{json, Value};
use xumi::fabric::{
    description::{self, Description},
    pir::{Delivery, Synthesis},
    profile::Profile,
    timing::{analyze_incremental, TimingCache},
    PinMap,
};

const SOURCE: &str = include_str!("../experiments/stage187/adder_timing/chain.xum");
const DEVICE: &str = include_str!("../experiments/stage187/adder_timing/device.toml");
const PINS: &str = include_str!("../experiments/stage187/adder_timing/pins.json");

fn pins() -> PinMap {
    let board: Value = serde_json::from_str(PINS).unwrap();
    serde_json::from_value(board["pins"].clone()).unwrap()
}

fn run(device: &Description, period: u32, profile: Profile) -> Result<Delivery, String> {
    let design = SOURCE.replace("1000ps", &format!("{period}ps"));
    let top = xumi::compile_with_timing("chain.xum", &design, &Default::default(), &[]).unwrap();
    Synthesis {
        design: &top.design,
        timing: &top.timing,
    }
    .run(device, &pins(), 1, Some(profile))
}

fn check_paths(delivery: &Delivery, period: u32, thin: bool) {
    let report = &delivery.analysis["scenarios"];
    assert_eq!(report["status"], "met");
    assert_eq!(report["checks"], 32);
    assert_eq!(delivery.image, [if thin { 1 } else { 2 }]);
    let slow = if thin {
        [50, 50, 790, 800]
    } else {
        [50, 50, 190, 200]
    };
    let fast = if thin {
        [36, 36, 676, 686]
    } else {
        [36, 36, 136, 146]
    };
    for (corner, latest, earliest) in [("slow", slow, 15), ("fast", fast, 10)] {
        let rows = report["corners"][corner]["checks"].as_array().unwrap();
        for (bit, delay) in latest.into_iter().enumerate() {
            let output = format!("q[{bit}]");
            for (check, slack) in [("hold", earliest), ("setup", period - delay)] {
                let mut operands = Vec::new();
                for row in rows
                    .iter()
                    .filter(|r| r["endpoint"] == output && r["check"] == check)
                {
                    assert_eq!(row["slack_ps"], slack.to_string(), "{row}");
                    let path = &row["path"];
                    let first = &delivery.circuit.cells[path["from"].as_u64().unwrap() as usize];
                    operands.push(first.name.split_once('[').unwrap().0);
                    let arcs = path["arcs"].as_array().unwrap();
                    if bit >= 2 && check == "setup" {
                        assert_eq!(arcs.len(), 4);
                        assert_eq!(arcs[1]["to"], "QCO");
                        assert_eq!(arcs[2]["from"], "CI");
                        assert_eq!(arcs[2]["to"], if bit == 2 { "Q0" } else { "QCO" });
                    } else {
                        assert_eq!(arcs.len(), 3);
                    }
                }
                operands.sort_unstable();
                assert_eq!(operands, ["a", "b"]);
            }
        }
    }
}

#[test]
fn every_profile_checks_early_and_late_carry_paths_before_scoring() {
    let part = description::compile(DEVICE).unwrap();
    let gap = description::compile(&DEVICE.replace("thin = [6,690]", "thin = {max=690}")).unwrap();
    for profile in Profile::ALL {
        let thin = matches!(profile, Profile::Area1 | Profile::Area2 | Profile::Area3);
        let baseline = run(&part, 1000, profile).unwrap();
        check_paths(&baseline, 1000, thin);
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

        for (device, period, reason) in
            [(&part, 799, "negative slack -1 ps"), (&gap, 1000, "(min)")]
        {
            let rerouted = run(device, period, profile).unwrap();
            check_paths(&rerouted, period, false);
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
        let error = run(&part, 199, profile).err().unwrap();
        assert!(error.contains("negative slack -1 ps"), "{error}");
        let restored = run(&part, 1000, profile).unwrap();
        assert_eq!(restored.image, baseline.image);
        assert_eq!(restored.analysis, baseline.analysis);
    }
}

#[test]
fn rerouted_carry_reopens_only_the_upper_sums_and_both_corners() {
    let part = description::compile(DEVICE).unwrap();
    let top = xumi::compile_with_timing("chain.xum", SOURCE, &Default::default(), &[]).unwrap();
    let thin = run(&part, 1000, Profile::Area1).unwrap();
    let wide = run(&part, 1000, Profile::Timing3).unwrap();
    for (prior, fresh) in [(&thin, &wide), (&wide, &thin)] {
        let saved = TimingCache::capture(&prior.circuit, &prior.layout, &prior.analysis);
        let (actual, work) = analyze_incremental(
            &part.device,
            &part.graph,
            &fresh.circuit,
            &fresh.layout,
            &top.timing,
            &part.bindings,
            Some(&saved),
        )
        .unwrap();
        assert_eq!(actual, fresh.analysis);
        assert_eq!(work["reason"], "routes");
        assert_eq!(work["reused_paths"], 4);
        assert_eq!(work["recomputed_paths"], 4);
        assert_eq!(work["recomputed_corners"], json!(["fast", "slow"]));
    }
}

fn rejects(source: &str, reason: &str) {
    let part = description::compile(source).unwrap();
    let error = run(&part, 1000, Profile::Balanced1).err().unwrap();
    assert!(
        error.contains("no eligible candidate") && error.contains(reason),
        "{error}"
    );
}

#[test]
fn no_complete_branch_can_mask_a_missing_carry_or_operand_bound() {
    for (complete, incomplete, pin) in [
        ("y = {r=[5,30],z=[7,40]}", "y = {r=[5,30]}", "A1->QCO"),
        ("v = {r=[5,30],z=[7,40]}", "v = {z=[7,40]}", "B1->Q1"),
        (
            "x = {p=[5,30],r=[5,30],z=[7,40]}",
            "x = {p=[5,30],z=[7,40]}",
            "A0->Q1",
        ),
        ("p=[8,40]", "p={min=8}", "CI->Q0"),
        ("z=[8,50]", "z={max=50}", "CI->QCO"),
        ("u = {p=[5,30],z=[5,30]}", "u = {p=[5,30]}", "B0->QCO"),
    ] {
        rejects(&DEVICE.replace(complete, incomplete), pin);
    }
}

#[test]
fn a_declared_reverse_bit_arc_is_an_obligation_in_every_corner() {
    let slow = DEVICE.replace("y = {r=[5,30]", "y = {p=[5,31],r=[5,30]");
    rejects(&slow, "A1->Q0");
    let both = slow.replace("y = {r=[4,20]", "y = {p=[4,21],r=[4,20]");
    rejects(&both.replace("p=[5,31]", "p={max=31}"), "A1->Q0");
    rejects(
        &both.replace("p=[5,31]", "p=[5,991]"),
        "negative slack -11 ps",
    );

    let ordinary = |data: &str| {
        data.replace("schema = 2", "schema = 2\ntiming_source = \"public paths\"")
            .replace(
                "initial=false",
                r#"initial=false,arcs=[{kind="comb",from="y",to="p",delay_ps=25}]"#,
            )
    };
    rejects(&ordinary(DEVICE), "A1->Q0");
    let good = description::compile(&ordinary(&both)).unwrap();
    let actual = run(&good, 1000, Profile::Area1).unwrap();
    let arcs = actual.analysis["arcs"].as_array().unwrap();
    assert!(arcs
        .iter()
        .any(|a| a["from"] == "A1" && a["to"] == "Q0" && a["delay_ps"] == 25));
    assert!(!arcs.iter().any(|a| a["from"] == "B1" && a["to"] == "Q0"));
    let checks = actual.analysis["scenarios"]["corners"]["slow"]["checks"]
        .as_array()
        .unwrap();
    assert!(checks
        .iter()
        .any(|r| r["endpoint"] == "q[0]" && r["slack_ps"] == "949"));
}

#[test]
fn physical_names_cannot_turn_outputs_into_sources_or_inputs_into_sinks() {
    for (change, reason) in [
        (
            "upper.comb.z = {p=[8,40]}",
            "invalid combinational source z",
        ),
        (
            "upper.comb.cin = {u=[8,40]}",
            "invalid combinational destination u",
        ),
    ] {
        let bad = DEVICE.replace("upper.comb.cin = {p=[8,40],z=[8,50]}", change);
        let error = description::compile(&bad).unwrap_err();
        assert!(error.contains(reason), "{error}");
    }
}

#[test]
fn a_wrapping_increment_has_no_phantom_operand_or_final_carry() {
    let device = DEVICE
        .lines()
        .filter(|line| !line.contains(".comb.u =") && !line.contains(".comb.v ="))
        .map(|line| {
            if line.starts_with("upper.comb.") {
                line.split_once(",z=").unwrap().0.to_owned() + "}"
            } else {
                line.to_owned()
            }
        })
        .collect::<Vec<_>>()
        .join("\n")
        .replace(r#",u="b0",v="b1""#, "")
        .replace(r#",u="b2""#, "")
        .replace(r#",z="q3""#, "")
        .replace(r#",b=["u","v"]"#, "")
        .replace(r#",b=["u"]"#, "")
        .replace("initial=false", "initial=true")
        .replace(r#"carry_in="cin",carry_out="z""#, r#"carry_in="cin""#);
    let part = description::compile(&device).unwrap();
    let source = SOURCE
        .replace(", in b: uint[3]", "")
        .replace("input b relative rising(clk) min 0ps max 0ps", "")
        .replace("uint[4]", "uint[3]")
        .replace("a +& b", "a +% 1");
    let mut pads = pins();
    pads.retain(|name, _| !name.starts_with("b[") && name != "q[3]");
    let top = xumi::compile_with_timing("wrap.xum", &source, &Default::default(), &[]).unwrap();
    let delivery = Synthesis {
        design: &top.design,
        timing: &top.timing,
    }
    .run(&part, &pads, 1, Some(Profile::Area1))
    .unwrap();
    assert_eq!(delivery.image, [1]);
    let report = &delivery.analysis["scenarios"];
    assert_eq!(report["status"], "met");
    assert_eq!(report["checks"], 12);
    let slow = report["corners"]["slow"]["checks"].as_array().unwrap();
    let late = slow
        .iter()
        .find(|r| r["endpoint"] == "q[2]" && r["check"] == "setup")
        .unwrap();
    assert_eq!(late["slack_ps"], "210");
    let arcs = &late["path"]["arcs"];
    assert_eq!(arcs[1]["to"], "QCO");
    assert_eq!(arcs[2]["from"], "CI");
    assert_eq!(arcs[2]["to"], "Q0");
}
