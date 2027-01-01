//! Physical endpoints in experiments/stage185/policy/mapped-endpoints.md.
use super::{select, select_mapped, Candidate, Profile, Targets};
use num_rational::BigRational;
use serde_json::json;
use std::collections::BTreeMap;

type Endpoints = BTreeMap<String, BigRational>;

fn ps(value: i64) -> BigRational {
    BigRational::from_integer(value.into())
}

fn fixture() -> (Targets, [Candidate; 2], [Endpoints; 2]) {
    let targets = Targets {
        available: [("sites".into(), 100)].into(),
        reference_ps: [
            ("wide".into(), ps(200)),
            ("low".into(), ps(200)),
            ("high".into(), ps(200)),
        ]
        .into(),
    };
    let candidates = [
        Candidate {
            key: "single".into(),
            occupied: [("sites".into(), 20)].into(),
            slack_ps: [("wide".into(), ps(40))].into(),
            ..Default::default()
        },
        Candidate {
            key: "twins".into(),
            occupied: [("sites".into(), 40)].into(),
            slack_ps: [("low".into(), ps(100)), ("high".into(), ps(80))].into(),
            ..Default::default()
        },
    ];
    let required = [
        [("wide".into(), ps(200))].into(),
        [("low".into(), ps(200)), ("high".into(), ps(200))].into(),
    ];
    (targets, candidates, required)
}

#[test]
fn disjoint_endpoints_compete_without_relaxing_the_common_set_selector() {
    let (mut targets, mut candidates, mut required) = fixture();
    for (profile, best) in [(Profile::Area3, 0), (Profile::Timing3, 1)] {
        let strict = select(profile, &targets, &candidates).unwrap();
        assert!(strict.winner.is_none());
        let choice = select_mapped(profile, &targets, &candidates, &required).unwrap();
        assert_eq!(choice.winner, Some(best));
        assert_eq!(choice.runner_up, Some(1 - best));
        let rows = &choice.report["candidates"];
        assert_eq!(rows[0]["required_endpoints"], json!(["wide"]));
        assert_eq!(rows[1]["required_endpoints"], json!(["high", "low"]));
        assert_eq!(rows[0]["timing"], "4/5");
        assert_eq!(rows[1]["timing"], "3/5");
        assert_eq!(rows[1]["limiting_endpoint"], "high");
        assert_eq!(
            choice.report["winner_minus_runner_up"]["slack_ps"],
            json!({})
        );
        candidates.reverse();
        required.reverse();
        assert_eq!(
            select_mapped(profile, &targets, &candidates, &required)
                .unwrap()
                .report,
            choice.report
        );
        candidates.reverse();
        required.reverse();
    }

    targets.reference_ps.insert("output".into(), ps(100));
    for checks in &mut required {
        checks.insert("output".into(), ps(100));
    }
    candidates[0].slack_ps.insert("output".into(), ps(90));
    candidates[1].slack_ps.insert("output".into(), ps(95));
    let result = select_mapped(Profile::Timing3, &targets, &candidates, &required).unwrap();
    assert_eq!(
        result.report["winner_minus_runner_up"],
        json!({
            "occupied":{"sites":20}, "slack_ps":{"output":"5"}
        })
    );
}

#[test]
fn partial_coverage_cannot_win_or_serve_as_a_witness() {
    let (targets, mut candidates, required) = fixture();
    let choose = |options: &[Candidate]| {
        select_mapped(Profile::Timing3, &targets, options, &required).unwrap()
    };
    let complete = choose(&candidates);
    candidates[1].slack_ps.remove("high");
    let missing = choose(&candidates);
    assert_eq!(missing.winner, Some(0));
    let row = &missing.report["candidates"][1];
    assert_eq!(row["required_endpoints"], json!(["high", "low"]));
    assert_eq!(row["rejected"], json!(["missing endpoint high"]));
    assert!(row["score"].is_null());
    candidates[1].slack_ps.insert("high".into(), ps(80));
    candidates[1].slack_ps.insert("wide".into(), ps(150));
    assert_eq!(choose(&candidates).winner, Some(0));
    candidates[1].slack_ps.remove("wide");
    candidates[1]
        .rejected
        .push("missing arc on a second path into high".into());
    assert_eq!(choose(&candidates).winner, Some(0));
    candidates[1].slack_ps.insert("high".into(), ps(-1));
    candidates[0].slack_ps.insert("wide".into(), ps(-20));
    let incomplete = choose(&candidates);
    assert!(incomplete.winner.is_none());
    assert_eq!(incomplete.witness, Some(0));
    candidates[1].rejected.clear();
    assert_eq!(choose(&candidates).witness, Some(1));
    candidates[0].slack_ps.insert("wide".into(), ps(40));
    candidates[1].slack_ps.insert("high".into(), ps(80));
    assert_eq!(choose(&candidates).report, complete.report);
}

#[test]
fn empty_checks_are_only_comparable_when_the_task_is_untimed() {
    let (mut targets, mut candidates, mut required) = fixture();
    candidates[0].slack_ps.clear();
    required[0].clear();
    targets.reference_ps.remove("wide");
    let result = select_mapped(Profile::Area3, &targets, &candidates, &required).unwrap();
    assert_eq!(result.winner, Some(1));
    assert!(result.report["candidates"][0]["score"].is_null());
    candidates[1].slack_ps.clear();
    required[1].clear();
    targets.reference_ps.clear();
    let area_only = select_mapped(Profile::Area3, &targets, &candidates, &required).unwrap();
    assert_eq!(area_only.winner, Some(0));
    assert_eq!(
        area_only.report,
        select(Profile::Area3, &targets, &candidates)
            .unwrap()
            .report
    );
}

#[test]
fn per_mapping_requirements_must_cover_exactly_the_recorded_budgets() {
    let (targets, candidates, mut required) = fixture();
    let error = |scopes: &[Endpoints]| {
        select_mapped(Profile::Timing3, &targets, &candidates, scopes).unwrap_err()
    };
    assert!(error(&required[..1]).contains("2 candidates"));
    required[1].insert("high".into(), ps(400));
    assert!(error(&required).contains("inconsistent timing budget at high"));
    required[1].remove("high");
    assert!(error(&required).contains("no mapping requires timing endpoint high"));
    required[1].insert("extra".into(), ps(200));
    assert!(error(&required).contains("unregistered timing endpoint extra"));
}
