//! Fixed, independent examples from experiments/stage185/policy. Keep the
//! measurements in physical units and expected results in reduced fractions.
use num_rational::BigRational;
use serde_json::{json, Value};
use xumi::fabric::profile::{select, Candidate, Profile, Selection, Targets, REVISION};

fn ps(value: i64) -> BigRational {
    BigRational::from_integer(value.into())
}

fn task() -> Targets {
    Targets {
        available: [("sites".into(), 100)].into(),
        reference_ps: [("setup".into(), ps(100))].into(),
    }
}

fn point(key: &str, used: u64, delay: i64) -> Candidate {
    Candidate {
        key: key.into(),
        occupied: [("sites".into(), used)].into(),
        slack_ps: [("setup".into(), ps(100 - delay))].into(),
        ..Candidate::default()
    }
}

fn row<'a>(selection: &'a Selection, key: &str) -> &'a Value {
    selection.report["candidates"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["key"] == key)
        .unwrap()
}

#[test]
fn nine_unique_optima_are_invariant_to_enumeration_order() {
    let choices = [
        point("a", 15, 99),
        point("b", 17, 88),
        point("c", 20, 79),
        point("d", 23, 75),
        point("e", 35, 64),
        point("f", 52, 52),
        point("g", 72, 40),
        point("h", 83, 36),
        point("i", 99, 34),
    ];
    let mut reverse = choices.clone();
    reverse.reverse();
    let permuted = [3usize, 7, 5, 1, 8, 2, 0, 4, 6].map(|i| choices[i].clone());
    let answers = [
        ("area-3", "a", "b", json!(["3/20", "99/100"])),
        ("area-2", "b", "c", json!(["39/25"])),
        ("area-1", "c", "d", json!(["119/100"])),
        ("balanced-1", "d", "e", json!(["49/50"])),
        ("balanced-2", "e", "f", json!(["5321/10000"])),
        ("balanced-3", "f", "e", json!(["13/25", "26/25"])),
        ("timing-1", "g", "h", json!(["38/25"])),
        ("timing-2", "h", "g", json!(["227/100"])),
        ("timing-3", "i", "h", json!(["17/50", "99/100"])),
    ];
    for (name, best, next, score) in answers {
        let profile: Profile = name.parse().unwrap();
        assert_eq!(profile.to_string(), name);
        assert_eq!(json!(profile), name);
        assert_eq!(
            serde_json::from_value::<Profile>(json!(name)).unwrap(),
            profile
        );
        let mut first = None;
        for input in [&choices, &reverse, &permuted] {
            let selection = select(profile, &task(), input).unwrap();
            assert_eq!(input[selection.winner.unwrap()].key, best, "{name}");
            assert_eq!(input[selection.runner_up.unwrap()].key, next, "{name}");
            assert_eq!(selection.report["revision"], REVISION);
            assert_eq!(selection.report["winner"], best);
            assert_eq!(selection.report["runner_up"], next);
            assert_eq!(selection.report["decided_by"], "score");
            assert_eq!(row(&selection, best)["score"], score);
            if let Some(original) = &first {
                assert_eq!(original, &selection.report);
            } else {
                first = Some(selection.report);
            }
        }
    }
    for bad in [
        "",
        "2",
        "area",
        "Area-1",
        "area-0",
        "timing-4",
        "balanced-2 ",
        "speed-2",
    ] {
        assert!(bad.parse::<Profile>().is_err());
        assert!(serde_json::from_value::<Profile>(json!(bad)).is_err());
    }
    assert!(serde_json::from_value::<Profile>(json!(2)).is_err());
}

#[test]
fn a_single_hold_violation_rules_out_the_faster_implementation() {
    let mut targets = task();
    targets.reference_ps.insert("hold".into(), ps(10));
    let mut pair = [point("shared", 40, 80), point("replica", 60, 65)];
    for c in &mut pair {
        c.slack_ps.insert("hold".into(), ps(10));
    }
    let original = pair.clone();
    for (profile, best) in [
        (Profile::Balanced1, 0),
        (Profile::Balanced2, 1),
        (Profile::Balanced3, 1),
    ] {
        let result = select(profile, &targets, &pair).unwrap();
        assert_eq!(result.winner, Some(best));
        if best == 1 {
            assert_eq!(
                result.report["winner_minus_runner_up"],
                json!({
                    "occupied":{"sites":20},"slack_ps":{"setup":"15"}
                })
            );
        }
    }
    pair[1].slack_ps.insert("hold".into(), ps(-1));
    for profile in Profile::ALL {
        let result = select(profile, &targets, &pair).unwrap();
        assert_eq!(result.winner, Some(0));
        assert!(result.witness.is_none());
        assert!(result.runner_up.is_none());
        let failed = row(&result, "replica");
        assert!(failed["score"].is_null());
        assert_eq!(failed["limiting_endpoint"], "hold");
        assert_eq!(failed["total_negative_slack_ps"], "-1");
        assert!(failed["rejected"][0].as_str().unwrap().contains("hold"));
    }
    pair[1].slack_ps.insert("hold".into(), ps(10));
    let profile = Profile::Balanced2;
    assert_eq!(
        select(profile, &targets, &pair).unwrap().report,
        select(profile, &targets, &original).unwrap().report
    );
}

#[test]
fn an_unreported_edge_or_a_known_behavior_failure_cannot_win() {
    let mut targets = task();
    targets.reference_ps = [("rise".into(), ps(100)), ("fall".into(), ps(100))].into();
    let mut choices = [point("complete", 50, 50), point("cheap", 1, 1)];
    for c in &mut choices {
        let s = c.slack_ps.remove("setup").unwrap();
        c.slack_ps = [("rise".into(), s.clone()), ("fall".into(), s)].into();
    }
    for profile in Profile::ALL {
        let baseline = select(profile, &targets, &choices).unwrap();
        assert_eq!(baseline.winner, Some(1));
        // OpenROAD #11751: reporting the falling edge can hide a lost rise.
        let rise = choices[1].slack_ps.remove("rise").unwrap();
        let missing = select(profile, &targets, &choices).unwrap();
        assert_eq!(missing.winner, Some(0));
        assert_eq!(
            row(&missing, "cheap")["rejected"][0],
            "missing endpoint rise"
        );
        assert!(row(&missing, "cheap")["timing"].is_null());
        choices[1].slack_ps.insert("rise".into(), rise);
        // An upstream equivalence failure (e.g. Yosys #6214) is a hard veto,
        // even when the broken implementation has better numbers in both axes.
        choices[1]
            .rejected
            .push("first capture: expected 1, observed 0".into());
        let wrong = select(profile, &targets, &choices).unwrap();
        assert_eq!(wrong.winner, Some(0));
        assert_eq!(row(&wrong, "cheap")["rejected"], json!(choices[1].rejected));
        choices[1].rejected.clear();
        assert_eq!(
            select(profile, &targets, &choices).unwrap().report,
            baseline.report
        );
    }
}

#[test]
fn dominance_and_each_tie_break_have_distinct_witnesses() {
    let choose = |choices: &[Candidate]| select(Profile::Area1, &task(), choices).unwrap();
    let x = point("x", 20, 60);
    let y = point("y", 30, 40);
    let z = point("z", 40, 20);
    let max = choose(&[x, y.clone(), point("dominated", 30, 41)]);
    assert_eq!(max.winner, Some(1));
    assert_eq!(max.report["decided_by"], "max");
    assert_eq!(row(&max, "dominated")["dominated_by"], "y");
    let sum = choose(&[y, z]);
    assert_eq!(sum.winner, Some(1));
    assert_eq!(sum.report["decided_by"], "sum");
    let mut equal = [point("b", 20, 40), point("a", 20, 40)];
    equal[1].peak = BigRational::new(1.into(), 2.into());
    let peak = choose(&equal);
    assert_eq!(peak.winner, Some(0));
    assert_eq!(peak.report["decided_by"], "peak");
    equal[0].peak = equal[1].peak.clone();
    let key = choose(&equal);
    assert_eq!(key.winner, Some(1));
    assert_eq!(key.report["decided_by"], "key");
    let frontier = choose(&[
        point("dominated", 21, 40),
        point("winner", 20, 40),
        point("alternate", 70, 30),
    ]);
    assert_eq!(frontier.report["runner_up"], "alternate");
}

#[test]
fn one_share_changes_the_result_even_beyond_double_precision() {
    let mut targets = task();
    targets.available.insert("sites".into(), u64::MAX);
    let pair = [point("a", u64::MAX, 1), point("z", u64::MAX - 1, 1)];
    let result = select(Profile::Balanced2, &targets, &pair).unwrap();
    assert_eq!(result.winner, Some(1));
    assert_eq!(
        row(&result, "z")["area"],
        "18446744073709551614/18446744073709551615"
    );
}

#[test]
fn pool_pressure_not_raw_count_decides_until_the_scarce_pool_is_reserved() {
    let mut targets = Targets {
        available: [("logic".into(), 32), ("multiply".into(), 8)].into(),
        ..Targets::default()
    };
    let choice = |key: &str, logic, multiply| Candidate {
        key: key.into(),
        occupied: [("logic".into(), logic), ("multiply".into(), multiply)].into(),
        ..Candidate::default()
    };
    let pair = [choice("soft", 8, 0), choice("hard", 0, 1)];
    for profile in Profile::ALL {
        let free = select(profile, &targets, &pair).unwrap();
        assert_eq!(free.winner, Some(1));
        assert_eq!(free.report["timing_applicable"].as_bool(), Some(false));
        assert!(row(&free, "hard")["timing"].is_null());
        assert_eq!(row(&free, "hard")["area"], "3/32");
        assert_eq!(row(&free, "hard")["limiting_pool"], "multiply");
        assert_eq!(row(&free, "soft")["area"], "3/16");
        targets.available.insert("multiply".into(), 0);
        let reserved = select(profile, &targets, &pair).unwrap();
        assert_eq!(reserved.winner, Some(0));
        assert_eq!(row(&reserved, "soft")["score"], json!(["1/4"]));
        assert!(row(&reserved, "hard")["rejected"][0]
            .as_str()
            .unwrap()
            .contains("multiply"));
        targets.available.insert("multiply".into(), 8);
        assert_eq!(
            select(profile, &targets, &pair).unwrap().report,
            free.report
        );
    }
}

#[test]
fn scope_and_physical_identity_are_not_candidate_options() {
    let mut choices = [
        point("ok", 90, 90),
        point("omit", 1, 1),
        point("invent", 1, 1),
        point("overload", 1, 1),
        point("gap", 1, 1),
    ];
    choices[1].occupied.clear();
    choices[2].occupied.insert("other".into(), 0);
    choices[3].peak = ps(2);
    choices[4].slack_ps.insert("unregistered".into(), ps(40));
    let profile = Profile::Balanced1;
    let targets = task();
    let ok = select(profile, &targets, &choices).unwrap();
    assert_eq!(ok.winner, Some(0));
    for c in &choices[1..] {
        assert!(row(&ok, &c.key)["score"].is_null());
        assert!(!row(&ok, &c.key)["rejected"].as_array().unwrap().is_empty());
    }
    choices[1].key.clear();
    assert!(select(profile, &targets, &choices).is_err());
    choices[1].key = "ok".into();
    assert!(select(profile, &targets, &choices).is_err());
    assert!(select(profile, &Targets::default(), &[])
        .unwrap_err()
        .contains("target"));
}

#[test]
fn real_edge_budgets_and_fractional_ps_set_the_normalized_worst_case() {
    let mut targets = task();
    targets.available.clear();
    let score = |targets: &Targets, slack| {
        let choice = Candidate {
            key: "fixed".into(),
            slack_ps: [("setup".into(), slack)].into(),
            ..Candidate::default()
        };
        select(Profile::Timing3, targets, &[choice]).unwrap().report["candidates"][0].clone()
    };
    let half = score(&targets, ps(20));
    assert_eq!(half["area"], "0");
    assert_eq!(half["timing"], "4/5");
    targets.reference_ps.insert("setup".into(), ps(200));
    assert_eq!(score(&targets, ps(120))["timing"], "2/5");
    assert_eq!(score(&targets, ps(201))["timing"], "0");
    let fraction = BigRational::new(1.into(), 3.into());
    assert_eq!(score(&targets, fraction)["timing"], "599/600");
    for bad in [0, -1] {
        targets.reference_ps.insert("setup".into(), ps(bad));
        assert!(select(Profile::Timing3, &targets, &[])
            .unwrap_err()
            .contains("positive"));
    }
}

#[test]
fn all_negative_means_diagnosis_without_delivery() {
    let mut targets = task();
    targets.reference_ps = [("setup".into(), ps(200)), ("hold".into(), ps(50))].into();
    let mut choices = [
        point("hold_failure", 1, 50),
        point("setup_failure", 99, 110),
        point("incomplete", 1, 101),
        point("unrouted", 1, 101),
    ];
    for c in &mut choices {
        c.slack_ps.insert("hold".into(), ps(50));
    }
    choices[0].slack_ps.insert("hold".into(), ps(-8));
    choices[2].slack_ps.remove("hold");
    choices[3].rejected.push("unrouted net".into());
    for profile in Profile::ALL {
        let result = select(profile, &targets, &choices).unwrap();
        assert!(result.winner.is_none());
        assert!(result.runner_up.is_none());
        assert_eq!(result.witness, Some(1));
        assert_eq!(result.report["witness"], "setup_failure");
        let witness = row(&result, "setup_failure");
        assert_eq!(witness["limiting_endpoint"], "setup");
        assert_eq!(witness["worst_slack_ps"], "-10");
        assert_eq!(witness["timing"], "21/20");
        assert!(witness["score"].is_null());
        let gaps = select(profile, &targets, &choices[2..]).unwrap();
        assert!(gaps.winner.is_none() && gaps.witness.is_none());
    }
}
