//! Exercise the public CLI against transfer identities and explicit reference observations.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const SLOT: &str = "experiments/stage134contracts/slot.xum";
const INPUT: &str = "experiments/stage134contracts/slot.jsonl";
const STREAM: &[&str] = &[
    SLOT,
    "--sim",
    INPUT,
    "--field",
    "data_out",
    "--order",
    "valid_in",
    "ready_in",
    "data_in",
    "data_out",
    "--match",
    "valid_out",
    "zero",
    "data_out",
    "--completion",
    "pulse",
    "done",
];

struct Temp(PathBuf);
impl Temp {
    fn new(name: &str) -> Self {
        let dir =
            std::env::temp_dir().join(format!("xumi-contracts {name} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn path(&self, file: &str) -> String {
        self.0.join(file).to_str().unwrap().to_owned()
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn run(args: &[&str], status: i32) -> Value {
    let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("contracts")
        .args(args)
        .output()
        .unwrap();
    assert_eq!(result.status.code(), Some(status), "{result:?}");
    assert!(result.stderr.is_empty(), "{result:?}");
    serde_json::from_slice(&result.stdout).unwrap()
}

#[test]
fn replacements_count_as_old_deliveries_and_new_acceptances() {
    let args = [STREAM, &["--drain", "2"]].concat();
    let report = run(&args, 0);
    assert_eq!(
        report["counts"],
        json!({"accepted":4,"delivered":3,"cancelled_ids":1,
        "hold":2,"cancel":1,"reset_checks":2,"completions":3,"unknown_inactive":0,"reference_pins":34})
    );
    assert_eq!(
        report["drain"],
        json!({"bound":2,"credited":4,"debited":3,"cancelled":1,
        "attempts":2,"drains":1,"breaks":1,"peak_wait":2,"pending":0,"wait":0,
        "premise_absent":2,"status":"cancelled"})
    );
    #[cfg(feature = "llvm-orc")]
    {
        let jit = run(&[&args[..], &["--engine", "orc"]].concat(), 0);
        assert_eq!(jit["engine"], "orc");
        assert_eq!(jit["counts"], report["counts"]);
        assert_eq!(jit["trace"], report["trace"]);
    }
    let wrong = run(
        &[
            SLOT,
            "--sim",
            INPUT,
            "--observe",
            "default",
            "--completion",
            "sticky",
            "done",
            "--drain",
            "2",
        ],
        1,
    );
    assert_eq!(wrong["first"]["rule"], "sticky");
    assert_eq!(wrong["first"]["index"], 6);
}

#[test]
fn replay_uses_the_stored_monitor_and_preserves_the_first_difference() {
    let temp = Temp::new("witness");
    let path = temp.path("prefix.json");
    let short = run(&[STREAM, &["--drain", "1", "--capture", &path]].concat(), 1);
    assert_eq!(short["drain"]["status"], "timeout");
    assert_eq!(short["first"]["index"], 3);
    assert_eq!(short["first"]["phase"], "after");
    assert_eq!(short["first"]["actual"], 1);
    let replay = run(&[SLOT, "--replay", &path, "--sim", INPUT], 1);
    assert_eq!(replay["reproduced"], true);
    assert_eq!(replay["simulated"], 3);
    assert_eq!(replay["first"], short["first"]);
    assert_eq!(replay["prefix_sha256"], short["prefix_sha256"]);
    fs::write(&path, r#"{"version":1,"request":{"capture":true}}"#).unwrap();
    assert_eq!(
        run(&[SLOT, "--replay", &path], 2)["error"],
        "invalid prefix format"
    );
}

#[test]
fn event_observation_keeps_both_phases_even_when_inputs_change_on_the_edge() {
    let temp = Temp::new("event");
    let path = temp.path("events.jsonl");
    fs::write(&path, r#"{"inputs":{"clk":0,"rst":1,"valid_in":0,"data_in":0,"ready_out":0}}
{"inputs":{"clk":1,"rst":1,"valid_in":0,"data_in":0,"ready_out":0}}
{"inputs":{"clk":0,"rst":0,"valid_in":0,"data_in":0,"ready_out":0}}
{"inputs":{"clk":1,"rst":0,"valid_in":1,"data_in":7,"ready_out":0},"before":{"valid_out":0},"expect":{"data_out":7}}
{"inputs":{"clk":0,"rst":0,"valid_in":1,"data_in":7,"ready_out":0},"expect":{"ready_in":0}}
{"inputs":{"clk":1,"rst":0,"valid_in":1,"data_in":8,"ready_out":1},"before":{"ready_in":1,"data_out":7},"expect":{"data_out":8}}
"#).unwrap();
    let report = run(&[SLOT, "--observe", "default", "--events", &path], 0);
    assert_eq!(report["counts"]["reference_pins"], 6);
    assert_eq!(report["bound"], json!({"edges":3,"rows":6}));

    let partial = include_str!("../experiments/stage47d/partial.jsonl").trim_end();
    let last = partial.strip_suffix('}').unwrap();
    fs::write(
        &path,
        format!(r#"{last},"expect":{{"data_out":{{"value":22,"known":30}}}}}}"#),
    )
    .unwrap();
    let args = [
        "experiments/stage47d/UnknownRead.xum",
        "--observe",
        "default",
        "--events",
        &path,
    ];
    let report = run(&args, 1);
    #[cfg(feature = "llvm-orc")]
    {
        let jit = run(&[&args[..], &["--engine", "orc"]].concat(), 1);
        assert_eq!(jit["engine"], "orc");
        assert_eq!(jit["first"], report["first"]);
        assert_eq!(jit["trace"], report["trace"]);
    }
    assert_eq!(report["first"]["actual"], json!({"value":15,"known":15}));
    assert_eq!(
        report["first"]["masks"],
        json!({"changed":8,"lost":16,"gained":1})
    );
}

#[test]
fn a_truncated_obligation_is_not_a_failure_or_a_pass() {
    let temp = Temp::new("cut");
    let path = temp.path("rows.jsonl");
    let text = fs::read_to_string(INPUT).unwrap();
    let cut = text.lines().take(3).collect::<Vec<_>>().join("\n");
    let args = [
        SLOT,
        "--sim",
        &path,
        "--observe",
        "default",
        "--completion",
        "pulse",
        "done",
        "--drain",
        "2",
    ];
    fs::write(&path, &cut).unwrap();
    let report = run(&args, 3);
    assert_eq!(report["status"], "incomplete");
    assert_eq!(report["drain"]["pending"], 1);
    assert_eq!(report["missing"], json!(["completion", "drain"]));
    fs::write(&path, cut.replacen(r#""debit":0"#, r#""debit":1"#, 1)).unwrap();
    let report = run(&args, 1);
    assert_eq!(report["first"]["rule"], "balance");
    assert_eq!(report["first"]["phase"], "before");
    fs::write(&path, cut.replacen(r#""rst":1"#, r#""rst":0,"rst":1"#, 1)).unwrap();
    assert!(run(&args, 2)["error"]
        .as_str()
        .unwrap()
        .contains("duplicate JSON key rst"));
}
