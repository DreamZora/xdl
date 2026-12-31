use num_bigint::BigUint;
use serde_json::{json, Value};
use std::{fs, process::Command};

fn check(raw: impl ToString, exit: i32) -> Value {
    let file = std::env::temp_dir().join(format!(
        "xumi-writes-{}-{}.json",
        std::process::id(),
        std::thread::current().name().unwrap()
    ));
    fs::write(&file, raw.to_string()).unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .args(["replay", "writes"])
        .arg(&file)
        .output()
        .unwrap();
    fs::remove_file(file).unwrap();
    assert_eq!(result.status.code(), Some(exit), "{result:?}");
    if exit == 2 {
        assert!(!result.stderr.is_empty());
        return Value::Null;
    }
    serde_json::from_slice(&result.stdout).unwrap()
}

#[test]
fn count_active_edges_including_resets_not_event_numbers() {
    let mut contract = json!({
        "edges":[390,398,402], "latency":1, "width":16, "depth":256,
        "accepted":[[390,255,23163]], "observed":[[402,255,23163]]
    });
    let late = check(&contract, 1);
    assert_eq!(late["differences"], 2);
    assert_eq!(
        late["first"],
        json!({"event":398, "kind":"missing",
        "accepted_at":390, "expected":[255,23163], "observed":null})
    );
    contract["observed"][0][0] = json!(398);
    assert_eq!(check(&contract, 0)["status"], "matched");
    check(contract.to_string().replacen('{', "{\"width\":16,", 1), 2);
    for bad in [
        json!([[390, 0, 3], [390, 0, 0]]),
        json!([[391, 0, 0]]),
        json!([[402, 0, 0]]),
        json!([[390, 256, 0]]),
        json!([[390, 0, 65536]]),
    ] {
        contract["accepted"] = bad;
        check(&contract, 2);
    }
}

#[test]
fn masked_fragments_keep_sequence_and_reject_unseen_edges() {
    let mut c = json!({
        "edges":[2,8,15,19], "sampled_edges":[2,8,15], "latency":1, "width":8, "depth":3,
        "accepted":[[2,0,255,0],[8,2,255,240]], "observed":[[15,2,67,64],[15,2,176,176]]
    });
    check(&c, 2); // The missing edge is idle but still needs a probe.
    c["sampled_edges"] = c["edges"].clone();
    let report = check(&c, 0);
    assert_eq!(report["enabled_bits"], 4);
    assert_eq!(report["zero_masks"], 1);
    assert_eq!(report["observed"], 1);
    assert_eq!(report["fragments"], 2);
    c["merged"] = json!(true);
    let merged = check(&c, 1);
    assert_eq!(merged["status"], "incomplete");
    assert_eq!(merged["coverage"], json!([[15, 2, 64], [15, 2, 176]]));
    c["merged"] = json!(false);
    for (fragment, kind, field, bits) in [
        (json!([15, 2, 0, 0]), "mask", "missing", 64),
        (json!([15, 2, 0, 64]), "data", "wrong_data", 64),
        (json!([15, 0, 64, 64]), "address", "wrong_address", 64),
        (json!([15, 2, 255, 240]), "duplicate", "duplicate", 176),
    ] {
        c["observed"][0] = fragment;
        let first = &check(&c, 1)["first"];
        assert_eq!(first["event"], 15);
        assert_eq!(first["sequence"], 2);
        assert_eq!(first["kind"], kind);
        assert_eq!(first[field], bits);
    }
}

#[test]
fn wide_masks_remain_exact_json_integers() {
    let bit = BigUint::from(1u32) << 4096usize;
    let raw = format!(
        r#"{{"edges":[1],"sampled_edges":[1],"latency":0,"width":4097,"depth":1,
        "accepted":[[1,0,{bit},{bit}]],"observed":[[1,0,0,{bit}]]}}"#
    );
    assert_eq!(
        check(raw, 1)["first"]["wrong_data"].to_string(),
        bit.to_string()
    );
}
