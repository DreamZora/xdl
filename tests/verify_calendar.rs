use serde_json::{json, Value};
use std::{fs, process::Command};

const CELL: &str = "experiments/stage152/cell.xum";
const BAD: &str = "experiments/stage152/overwrite.xum";
const CAL: &str = "experiments/stage152/cell.json";

fn verify(args: &[&str], code: i32) -> Value {
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("verify")
        .args(args)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(code), "{output:?}");
    serde_json::from_slice(&output.stdout).unwrap()
}

fn with_fixture(text: &str, test: impl FnOnce(&str)) {
    let file = std::env::temp_dir().join(format!(
        "xumi-calendar-{}-{}.json",
        std::process::id(),
        std::thread::current().name().unwrap()
    ));
    fs::write(&file, text).unwrap();
    test(file.to_str().unwrap());
    fs::remove_file(file).unwrap();
}

fn calendar() -> Value {
    serde_json::from_str(include_str!("../experiments/stage152/cell.json")).unwrap()
}

#[test]
fn full_product_finds_and_replays_shortest_partial_write_failure() {
    for args in [
        vec![CELL, "--calendar", CAL],
        vec![CELL, "--equiv", CELL, "--calendar", CAL],
    ] {
        let good = verify(&args, 0);
        assert_eq!(good["status"], "bounded");
        assert_eq!(good["paths"], 16);
        assert_eq!(good["activations"]["7"], 16);
    }
    let mut bad = verify(&[CELL, "--equiv", BAD, "--calendar", CAL], 1);
    assert_eq!(bad["failed_paths"], 8);
    assert_eq!(bad["witness"]["step"], 7);
    assert_eq!(bad["witness"]["difference"], 2);
    assert_eq!(bad["design"]["domains"]["reader"]["edge"], "Falling");
    with_fixture(&bad.to_string(), |file| {
        let same = verify(&["replay", CELL, "--equiv", BAD, "--report", file], 1);
        assert_eq!(same["reproduced"], true);
        let repaired = verify(&["replay", CELL, "--equiv", CELL, "--report", file], 0);
        assert_eq!(repaired["status"], "sampled");
        assert_eq!(repaired["reproduced"], false);
        verify(&["replay", BAD, "--equiv", CELL, "--report", file], 2);
        verify(&["replay", BAD, "--report", file], 2);
    });
    bad["witness"]["inputs"][0]["w"] = json!(1);
    with_fixture(&bad.to_string(), |file| {
        verify(&["replay", CELL, "--equiv", BAD, "--report", file], 2);
    });
}

#[test]
fn unknown_high_bit_does_not_hide_a_known_low_bit_or_prove_a_full_word() {
    let mut plan = calendar();
    plan["events"][3]["inputs"]["mask"] = json!(1);
    plan["events"][6]["expect"] = json!({"q":"inputs.6.data"});
    plan["events"][6]["mask"] = json!({"q":1});
    with_fixture(&plan.to_string(), |file| {
        assert_eq!(verify(&[CELL, "--calendar", file], 0)["status"], "bounded");
        let result = verify(&[CELL, "--calendar", file, "--equiv", CELL], 5);
        assert_eq!(result["unresolved"]["step"], 7);
        assert_eq!(result["unresolved"]["known"], 1);
    });
    plan["events"][6]["mask"] = json!({"q":3});
    with_fixture(&plan.to_string(), |file| {
        assert_eq!(verify(&[CELL, "--calendar", file], 5)["status"], "unknown");
    });
    plan["events"][6]["expect"] = json!({"q":0});
    with_fixture(&plan.to_string(), |file| {
        let result = verify(&[CELL, "--calendar", file], 1);
        assert_eq!(result["witness"]["difference"], 1);
        assert_eq!(result["failed_paths"], 8);
    });
}

#[test]
fn a_masked_off_write_cannot_collide_and_a_real_collision_is_never_skipped() {
    let mut plan = calendar();
    plan["events"][6]["inputs"]["w"] = json!(1);
    let inputs = &mut plan["events"][5]["inputs"];
    inputs["r"] = json!(0);
    inputs["fetch"] = json!(1);
    inputs["mask"] = json!(0);
    plan["events"].as_array_mut().unwrap().truncate(6);
    plan["events"][5]["expect"] = json!({"q":"inputs.4.data"});
    with_fixture(&plan.to_string(), |file| {
        assert_eq!(verify(&[CELL, "--calendar", file], 0)["status"], "bounded");
    });
    plan["events"][5]["inputs"]["mask"] = json!([0, 2]);
    let report = verify_plan(&plan, 1);
    assert_eq!(report["failed_paths"], 16);
    assert_eq!(report["witness"]["step"], 6);
    assert_eq!(report["witness"]["code"], "E_RAM_COLLISION");
    with_fixture(&report.to_string(), |file| {
        assert_eq!(
            verify(&["replay", CELL, "--report", file], 1)["reproduced"],
            true
        );
    });
}

fn verify_plan(plan: &Value, code: i32) -> Value {
    let mut result = Value::Null;
    with_fixture(&plan.to_string(), |name| {
        result = verify(&[CELL, "--calendar", name], code)
    });
    result
}

#[test]
fn coverage_and_assumptions_are_not_proofs() {
    let mut plan = calendar();
    plan["events"][6]["assume"] = json!({"fetch":0});
    let report = verify_plan(&plan, 3);
    assert_eq!(report["paths"], 0);
    assert_eq!(report["status"], "uncovered");
    plan["events"][6]["assume"] = json!({});
    plan["events"][6]["when"] = json!({"fetch":0});
    let report = verify_plan(&plan, 3);
    assert_eq!(report["paths"], 16);
    assert_eq!(report["activations"]["7"], 0);
    plan["events"][6]["when"] = json!({"fetch":1});
    plan["events"][3]["assume"] = json!({"data":1});
    plan["events"][5]["assume"] = json!({"data":2});
    assert_eq!(verify_plan(&plan, 0)["status"], "sampled");
    let mut large = calendar();
    large["events"] = json!(vec![large["events"][3].clone(); 20]);
    large["events"][1]["expect"] = json!({"q":0});
    assert_eq!(verify_plan(&large, 5)["reason"], "event_budget");
    assert_eq!(
        verify(&[CELL, "--calendar", CAL, "--timeout", "0.000000001"], 4)["status"],
        "timeout"
    );
}

#[test]
fn invalid_rows_fail_before_search_even_when_unreachable() {
    for (field, invalid) in [
        ("when", json!({"bad_pin":1})),
        ("mask", json!({"q":0})),
        ("expect", json!({"q":"inputs.8.data"})),
        ("expect", json!({"q":"inputs.4.save"})),
        ("assume", json!({"q":0})),
    ] {
        let mut plan = calendar();
        plan["events"][1]["assume"] = json!({"r":1});
        plan["events"][6][field] = invalid;
        let report = verify_plan(&plan, 2);
        assert!(
            report["error"].as_str().unwrap().contains("event 7:"),
            "{report}"
        );
    }
    for domain in [json!([]), json!([0, 0]), json!(4), json!(1.0)] {
        let mut plan = calendar();
        plan["events"][5]["inputs"]["data"] = domain;
        verify_plan(&plan, 2);
    }
    with_fixture(r#"{"first":1,"first":2}"#, |file| {
        assert!(verify(&[CELL, "--calendar", file], 2)["error"]
            .as_str()
            .unwrap()
            .contains("duplicate"));
    });
    verify(&[CELL, "--calendar", CAL, "--yosys", "no"], 2);
    verify(&[CELL, "--calendar", CAL, "--depth", "3"], 2);
}

#[test]
fn queue_search_can_see_earlier_loss_on_a_later_path() {
    let old = "experiments/stage152/queue/good.xum";
    let bad = "experiments/stage152/queue/bad.xum";
    let plan = "experiments/stage152/queue/plan.json";
    let result = verify(&[old, "--equiv", bad, "--calendar", plan], 1);
    assert_eq!(result["paths"], 32);
    assert_eq!(result["failed_paths"], 16);
    assert_eq!(result["witness"]["step"], 17);
    assert_eq!(result["witness"]["path"], 3);
    assert_eq!(result["activations"]["17"], 16);
    assert_eq!(verify(&[bad, "--calendar", plan], 1)["failed_paths"], 12);
}
