//! Contract eligibility is independent of a friendly request trace. A lock
//! fixes the actual workload even when no emitted hardware bit changes.
#![cfg(feature = "native")]
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

const BASE: &str = r#"module="table"
depth=3
read_width=8
write_width=16
mask_grain=8
readers=2
writers=2
"#;

const REQUESTS: &str = r#"{"rst":1,"wa":0,"data":0,"we":0,"mask":0,"re":0,"ra":0}
{"rst":0,"wa":4,"data":305419896,"we":3,"mask":15,"re":0,"ra":0}
{"rst":0,"wa":0,"data":305419896,"we":3,"mask":9,"re":3,"ra":8}
{"rst":0,"wa":0,"data":305419896,"we":3,"mask":5,"re":3,"ra":8}
"#;
const CHOOSE: &[&str] = &["--select", "parallel", "--out", "chosen"];

struct Work(PathBuf);
impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

impl Work {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "xumi-select-{}-{}",
            std::process::id(),
            std::thread::current().name().unwrap()
        ));
        fs::create_dir(&path).unwrap();
        let work = Self(path);
        work.save("plan", BASE);
        work.save("requests", REQUESTS);
        work
    }
    fn save(&self, name: &str, text: &str) {
        fs::write(self.0.join(name), text).unwrap();
    }
    fn invoke(&self, args: &[&str], status: i32, reason: &str) -> Value {
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .env_clear()
            .args(["memory", "select", "plan", "--requests", "requests"])
            .args(args)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(status), "{output:?}");
        if status == 1 {
            assert!(
                output.stdout.is_empty()
                    && String::from_utf8_lossy(&output.stderr).contains(reason),
                "{output:?}"
            );
            return Value::Null;
        }
        assert!(output.stderr.is_empty(), "{output:?}");
        let report: Value = serde_json::from_slice(&output.stdout).unwrap();
        if status == 2 {
            assert!(report["selected"].is_null());
            assert_eq!(report["status"], "rejected");
        }
        report
    }
}
fn candidate<'a>(report: &'a Value, name: &str) -> &'a Value {
    report["candidates"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["strategy"] == name)
        .unwrap()
}

#[test]
fn grants_count_only_at_the_active_edge_and_never_select_by_default() {
    let work = Work::new();
    let report = work.invoke(&[], 0, "");
    assert_eq!(report["status"], "compared");
    assert!(report["selected"].is_null());
    assert_eq!(report["fastest_on_trace"], json!(["parallel", "banked"]));
    for (policy, cycles, dual, banks, bits) in [
        ("parallel", 6, 2, 4, 192),
        ("banked", 6, 1, 4, 96),
        ("arbitrate", 7, 0, 2, 96),
    ] {
        let entry = candidate(&report, policy);
        assert_eq!(entry["cycles"], cycles);
        assert_eq!(entry["retries"], cycles - 4);
        assert_eq!(entry["reads"], 4);
        assert_eq!(entry["collisions"], 1);
        assert_eq!(entry["accepted"], 6);
        assert_eq!(entry["dual_grants"], dual);
        assert_eq!(entry["banks"], banks);
        assert_eq!(entry["ram_bits"], bits);
    }
}

#[test]
fn ineligible_implementations_cannot_publish() {
    let work = Work::new();
    for (add, needle) in [
        ("latency=2", "latency"),
        ("read_mode='read_new'", "read_old"),
        ("initial='zero'", "not RAM contents"),
        ("max_ram_bits=100", "192 bits"),
        ("max_banks=2", "4 logical banks"),
        ("max_cycles=5", "6 cycles"),
        ("max_register_bits=8", "including read ports"),
        ("collision='grant_one'", "expected one grant"),
    ] {
        work.save("plan", &format!("{BASE}{add}"));
        let r = work.invoke(CHOOSE, 2, "");
        assert!(
            candidate(&r, "parallel")["reason"]
                .as_str()
                .unwrap()
                .contains(needle),
            "{r}"
        );
        assert!(!work.0.join("chosen").exists());
    }
    for (requirement, eligible) in [
        ("throughput='disjoint'", vec!["parallel"]),
        ("throughput='distinct_banks'", vec!["parallel", "banked"]),
        ("collision='reject_pair'", vec!["parallel"]),
    ] {
        work.save("plan", &format!("{BASE}{requirement}"));
        // Only a reset and two writers targeting different banks.
        work.save(
            "requests",
            &REQUESTS.lines().take(2).collect::<Vec<_>>().join("\n"),
        );
        let r = work.invoke(&[], 0, "");
        let accepted: Vec<_> = r["candidates"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|c| c["compatible"] == true)
            .map(|c| c["strategy"].as_str().unwrap())
            .collect();
        assert_eq!(accepted, eligible);
    }
    work.invoke(&["--macro", "unreviewed.toml"], 1, "E_TRUST");
    let r = work.invoke(
        &[
            "--select", "macro", "--out", "chosen", "--macro", "missing", "--trust",
        ],
        2,
        "",
    );
    assert!(candidate(&r, "macro")["reason"]
        .as_str()
        .unwrap()
        .contains("addresses=paired"));
    assert!(!work.0.join("chosen").exists());
}

#[test]
fn rebuild_detects_equal_cost_workload_changes_and_stale_deliveries() {
    let work = Work::new();
    let report = work.invoke(CHOOSE, 0, "");
    let check = [CHOOSE, &["--check"]].concat();
    assert_eq!(report["selected"], "parallel");
    let lock: Value =
        serde_json::from_slice(&fs::read(work.0.join("chosen/selection.lock")).unwrap()).unwrap();
    assert_eq!(&lock["candidate"], candidate(&report, "parallel"));
    work.invoke(CHOOSE, 1, "new directory");
    work.save("requests", &REQUESTS.replace("305419896", "305419897"));
    work.invoke(&check, 1, "stale chosen/selection.lock");
    work.save("requests", REQUESTS);
    for entry in ["table.xum", "table.json", "selection.lock"] {
        let file = work.0.join("chosen").join(entry);
        let original = fs::read(&file).unwrap();
        fs::write(&file, "old").unwrap();
        work.invoke(&check, 1, &format!("stale chosen/{entry}"));
        assert_eq!(fs::read(&file).unwrap(), b"old");
        fs::write(&file, original).unwrap();
    }
    work.save("chosen/mapped.v", "stale");
    work.invoke(&check, 1, "unexpected file");
    fs::remove_file(work.0.join("chosen/mapped.v")).unwrap();
    assert_eq!(work.invoke(&check, 0, "")["status"], "checked");
}

#[test]
fn partial_unknowns_reject_prefill_even_if_a_sibling_byte_is_written() {
    let work = Work::new();
    let rows = REQUESTS.replacen("\"mask\":15", "\"mask\":13", 1);
    work.save("requests", &rows);
    assert_eq!(
        candidate(&work.invoke(&[], 0, ""), "parallel")["first_unknown"],
        3
    );
    work.save("plan", &format!("{BASE}initial='prefill'"));
    let report = work.invoke(CHOOSE, 2, "");
    assert!(candidate(&report, "parallel")["reason"]
        .as_str()
        .unwrap()
        .contains("cycle 3"));
    work.save("requests", &rows.replace("\"re\":3", "\"re\":3,\"re\":1"));
    work.invoke(CHOOSE, 1, "duplicate port re");
    work.save("requests", REQUESTS);
    assert_eq!(work.invoke(CHOOSE, 0, "")["selected"], "parallel");
}

#[test]
fn single_and_replicated_storage_keep_more_than_one_machine_word() {
    let work = Work::new();
    let high = (num_bigint::BigUint::from(1u32) << 256usize).to_string();
    for (readers, name) in [(1, "single"), (3, "replicate")] {
        work.save("plan",&format!("module='flags'\ndepth=1\nread_width=257\nwrite_width=257\nmask_grain=257\nwriters=1\nreaders={readers}"));
        work.save(
            "requests",
            &format!(
                r#"{{"rst":1,"re":0,"we":0,"ra":0,"wa":0,"mask":0,"data":0}}
{{"rst":0,"re":0,"we":1,"ra":0,"wa":0,"mask":1,"data":{high}}}
{{"rst":0,"re":{},"we":0,"ra":0,"wa":0,"mask":0,"data":0}}"#,
                (1 << readers) - 1
            ),
        );
        let r = work.invoke(&["--select", name, "--out", name], 0, "");
        assert_eq!(r["fastest_on_trace"], json!([name]));
        let c = candidate(&r, name);
        assert!(c["first_unknown"].is_null());
        assert_eq!(c["ram_bits"], readers * 257);
        assert_eq!(c["reads"], readers);
    }
}
