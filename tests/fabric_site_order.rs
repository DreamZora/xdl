//! A late, nearby site is always routable. Other sites can drive the same
//! conductors, but have different configuration, delay, and pool requirements.
use serde_json::Value;
use xumi::fabric::{
    description,
    pir::{Algorithm, Delivery, Synthesis},
    profile::Profile,
};

const PART: &str = include_str!("../experiments/stage188/site-order/device.toml");
const XOR: &str = include_str!("../experiments/stage185/hardware/lanes/lanes.xum");
const PINS: &str = include_str!("../experiments/stage185/hardware/lanes/pins.json");

fn large(source: &str) -> String {
    source
        .replace("bits = 16", "bits = 1048592")
        .replace("source=[0,2]", "source=[0,131074]")
}

fn run(raw: &str, profile: Option<Profile>, solver: Option<Algorithm>) -> Result<Delivery, String> {
    let part = description::compile(raw).unwrap();
    let board: Value = serde_json::from_str(PINS).unwrap();
    let pins = serde_json::from_value(board["pins"].clone()).unwrap();
    let top = xumi::compile_with_timing("lanes.xum", XOR, &Default::default(), &[]).unwrap();
    Synthesis {
        design: &top.design,
        timing: &top.timing,
    }
    .run_with(&part, &pins, 1, profile, solver)
}

fn read(bytes: &[u8]) -> u8 {
    assert_eq!(bytes[0], 0x76); // Three switches and all four XOR rows.
    assert!(bytes[2..].iter().all(|&byte| byte == 0));
    bytes[1]
}

#[test]
fn ranked_placements_recover_a_legal_circuit_without_rerouting() {
    let (head, choices) = PART.split_once("  { name=\"bank9\"").unwrap();
    let (rows, tail) = choices.split_once("\n]\nswitches").unwrap();
    let sites = format!("  {{ name=\"bank9\"{rows}");
    let flipped = format!(
        "{head}{}\n]\nswitches{tail}",
        sites.lines().rev().collect::<Vec<_>>().join("\n")
    );
    for raw in [PART, &flipped] {
        let full = large(raw);
        let unranked = run(&full, None, None).unwrap();
        assert_eq!(read(&unranked.image), 9);
        assert!(unranked.optimization.is_null());
        let failed = run(&full, Some(Profile::Timing3), Some(Algorithm::Negotiated))
            .err()
            .unwrap();
        assert!(
            failed.contains("no eligible candidate") && failed.contains("-250"),
            "{failed}"
        );

        for ((policy, first), winner) in Profile::ALL
            .into_iter()
            .zip([5, 8, 1, 3, 6, 0, 2, 7, 4])
            .zip([5, 8, 8, 3, 0, 0, 2, 7, 4])
        {
            for sampled in [false, true] {
                let result = run(if sampled { &full } else { raw }, Some(policy), None).unwrap();
                assert_eq!(result.image.len(), if sampled { 131074 } else { 2 });
                assert_eq!(read(&result.image), winner, "{policy} sampled={sampled}");
                let report = &result.optimization;
                let candidates = report["candidates"].as_array().unwrap();
                assert_eq!(candidates.len(), if sampled { 3 } else { 10 });
                assert_eq!(report["layouts_exhaustive"], !sampled);
                let trials = if sampled {
                    let stats = &report["sampled_trials"];
                    assert!(stats["route_calls"].as_u64().unwrap().is_multiple_of(4));
                    assert_eq!(stats["same_terminal_proposals"], 8);
                    stats
                } else {
                    &report["search_trials"]
                };
                let key: Value =
                    serde_json::from_str(trials["first_checked"].as_str().unwrap()).unwrap();
                assert!(key[1]
                    .as_array()
                    .unwrap()
                    .contains(&Value::String(format!("bank{first}"))));
                let late = candidates
                    .iter()
                    .find(|row| row["occupied"]["tracks"] == 100)
                    .unwrap();
                assert!(late["score"].is_null());
                assert_eq!(late["worst_slack_ps"], "-250");
            }
        }
    }
}

#[test]
fn same_terminal_guesses_never_override_real_checks() {
    let full = large(PART);
    let fast = |source: &str| run(source, Some(Profile::Timing3), None);
    let change = |source: &str, site: usize, from: &str, to: &str| {
        let name = format!("name=\"bank{site}\"");
        let line = source.lines().find(|line| line.contains(&name)).unwrap();
        assert!(line.contains(from));
        source.replace(line, &line.replace(from, to))
    };
    let conflict =
        |source: &str, site| change(source, site, "writes=[", "writes=[{bit=6,value=false},");
    let bad = conflict(&full, 4);
    let missing = full.replace(
        "table4.comb = {l={out=[5,340]}",
        "table4.comb = {l={out={max=340}}",
    );
    let unconnected = change(&full, 4, "l=\"u\"", "l=\"unused\"");
    let (_, corner) = full.split_once("[scenarios.corners.nominal]").unwrap();
    let slow = format!(
        "{full}\n[scenarios.corners.other]{}",
        corner
            .replace("corners.nominal", "corners.other")
            .replace("[5,340]", "[5,940]")
    );
    for source in [&bad, &missing, &unconnected, &slow] {
        let delivered = fast(source).unwrap();
        assert_eq!(read(&delivered.image), 7);
    }
    let both = conflict(&bad, 7);
    let rejected = fast(&both).err().unwrap();
    assert!(
        rejected.contains("no eligible candidate") && rejected.contains("bit 6"),
        "{rejected}"
    );
    let restored_near = both.replace("[5,1200]", "[5,900]");
    assert_eq!(read(&fast(&restored_near).unwrap().image), 9);
    assert_eq!(read(&fast(&full).unwrap().image), 4);
}
