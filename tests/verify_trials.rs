use serde_json::{json, Value};
use std::{fs, process::Command};

const ADDER: &str = "examples/adder/next.xum";
const ELASTIC: &str = "examples/elastic/next.xum";
const SEED: &str = "experiments/stage134equiv/trials/adder.json";
const ALARMS: &str = "examples/imports/AlarmPanel.xum";
const ACK: &str = "experiments/stage134equiv/trials/alarmpanel.json";
const STALL: &str = "experiments/stage134equiv/trials/elastic.json";

fn verify(args: &[&str], status: i32) -> Value {
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("verify")
        .args(args)
        .env_clear()
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(status), "{output:?}");
    serde_json::from_slice(&output.stdout).unwrap()
}

#[test]
fn original_seed_uses_sorted_inputs_first_reset_and_full_width() {
    let result = verify(&["stimulus", ELASTIC, "--seed", "2501", "--count", "8"], 0);
    assert_eq!(
        result["inputs"][0],
        json!({"data_in":45,"ready_out":0,"rst":1,"valid_in":0})
    );
    assert_eq!(
        result["inputs"][7],
        json!({"data_in":21,"ready_out":0,"rst":0,"valid_in":1})
    );

    let wide = verify(
        &[
            "stimulus",
            ADDER,
            "-P",
            "W=65",
            "--seed",
            "281474976710715",
            "--count",
            "1",
        ],
        0,
    );
    assert_eq!(wide["inputs"][0]["a"].to_string(), "36054981817755902738");
    assert_eq!(wide["inputs"][0]["b"].to_string(), "12824852155084266633");
    let score = verify(&["score", ADDER, "--trials", SEED], 0);
    assert_eq!(score["status"], "sampled");
    assert_eq!(score["counts"]["activation"], 2);
    assert_eq!(score["coverage"]["carry"], json!({"hits":2,"first":4}));
}

#[test]
fn first_post_edge_error_precedes_failed_hold_on_the_next_pre_edge() {
    let pass = verify(&["score", ELASTIC, "--trials", STALL], 0);
    assert_eq!(
        pass["counts"],
        json!({"before":3,"after":4,"activation":1,"assertion_failures":0})
    );
    assert_eq!(pass["coverage"]["reset_occupied"]["first"], 4);

    let path = std::env::temp_dir().join(format!("xumi verify stall {}.xum", std::process::id()));
    let mutant = fs::read_to_string(ELASTIC)
        .unwrap()
        .replace("(ready & valid_in) ?", "valid_in ?");
    fs::write(&path, mutant).unwrap();
    let result = verify(&["score", path.to_str().unwrap(), "--trials", STALL], 1);
    // A stale reference that also expects the wrong write must not mask
    // the actual stalled-payload violation.
    let mut stale: Value = serde_json::from_str(&fs::read_to_string(STALL).unwrap()).unwrap();
    stale["frames"][2]["after"]["data_out"] = json!(7);
    stale["frames"][3]["before"]["data_out"] = json!(7);
    let contract = path.with_extension("json");
    fs::write(&contract, stale.to_string()).unwrap();
    let independent = verify(
        &[
            "score",
            path.to_str().unwrap(),
            "--trials",
            contract.to_str().unwrap(),
        ],
        1,
    );
    fs::remove_file(&path).unwrap();
    fs::remove_file(&contract).unwrap();
    assert!(independent["first"].get("difference").is_none());
    assert_eq!(independent["first"]["assertion"]["step"], 4);

    let first = &result["first"];
    assert_eq!(result["status"], "failed");
    assert_eq!(first["difference"]["step"], 3);
    assert_eq!(first["difference"]["phase"], "after");
    assert_eq!(first["difference"]["signal"], "data_out");
    assert_eq!(first["difference"]["actual"]["data_out"], 7);
    assert_eq!(first["difference"]["expected"]["data_out"], 5);
    assert_eq!(first["equivalence"]["step"], 4);
    assert_eq!(first["assertion"]["step"], 4);
    assert_eq!(first["assertion"]["phase"], "before");
}

#[test]
fn acknowledgement_mask_selects_previously_pending_bits() {
    let pass = verify(
        &[
            "score",
            ALARMS,
            "--library-root",
            "examples/imports",
            "--trials",
            ACK,
        ],
        0,
    );
    assert_eq!(pass["counts"]["activation"], 2);
    assert_eq!(
        pass["coverage"],
        json!({
            "raise_and_ack":{"hits":2,"first":3}, "clear":{"hits":1,"first":3},
            "separate":{"hits":2,"first":3}, "both":{"hits":2,"first":2}
        })
    );
    let path = std::env::temp_dir().join(format!("xumi ack {}.xum", std::process::id()));
    let mutant = fs::read_to_string(ALARMS)
        .unwrap()
        .replace("import alerts", "import platform.alerts")
        .replace("ack = ack_power", "ack = ack_thermal");
    fs::write(&path, mutant).unwrap();
    let result = verify(
        &[
            "score",
            path.to_str().unwrap(),
            "--trials",
            ACK,
            "--library",
            "platform.alerts=examples/imports/alerts.xum",
        ],
        1,
    );
    fs::remove_file(&path).unwrap();
    assert_eq!(result["counts"]["assertion_failures"], 1);
    assert_eq!(result["first"]["assertion"]["step"], 4);
    assert_eq!(result["first"]["difference"]["actual"]["power_pending"], 7);
    assert_eq!(
        result["first"]["difference"]["expected"]["power_pending"],
        6
    );
}

#[test]
fn missed_bins_empty_activation_and_invalid_contracts_are_not_passes() {
    let path = std::env::temp_dir().join(format!("xumi verify cases {}.json", std::process::id()));
    let file = fs::read_to_string(SEED).unwrap();
    let run = |text: &str, status| {
        fs::write(&path, text).unwrap();
        verify(
            &["score", ADDER, "--trials", path.to_str().unwrap()],
            status,
        )
    };
    let mut trials: Value = serde_json::from_str(&file).unwrap();
    trials["coverage"]["rare"] = json!({"inputs.cin":1,"after.sum_out":0});
    let missing = run(&trials.to_string(), 3);
    assert_eq!(missing["missing"], json!(["rare"]));
    assert_eq!(missing["coverage"]["rare"], json!({"hits":0,"first":null}));
    trials["coverage"].as_object_mut().unwrap().remove("rare");
    trials["monitor"]["when"] = json!({"inputs.a":0});
    let inactive = run(&trials.to_string(), 3);
    assert_eq!(inactive["counts"]["activation"], 0);
    assert_eq!(inactive["missing"], json!([]));
    trials["monitor"]["when"] = json!({});
    trials["monitor"]["check"] = json!({"sum_out":"previous.after.sum_out"});
    assert_eq!(run(&trials.to_string(), 5)["status"], "unknown");

    for bad in [
        file.replace("\"sum_out\":125", "\"sum_out\":125,\"sum_out\":125"),
        file.replace("\"sum_out\":125", "\"sum_out\":null"),
        file.replace("inputs.cin", "inputs.missing"),
        file.replace("after.carry", "before.carry"),
        file.replace(r#""inputs.cin":1"#, r#""inputs.cin":{"eq":1,"ne":0}"#),
        file.replace(r#""inputs.cin":1"#, r#""inputs.cin":{"eq":1,"mask":[]}"#),
        file.replace(
            r#""inputs.cin":1"#,
            r#""inputs.cin":{"eq":1,"mask":"inputs.a"}"#,
        ),
        file.replace(r#""inputs.cin":1"#, r#""inputs.cin":{"eq":1,"exclude":2}"#),
    ] {
        assert_eq!(run(&bad, 2)["status"], "error");
    }
    fs::remove_file(&path).unwrap();
}
