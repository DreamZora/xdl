//! The public CLI runs both front ends over the same simulation plan.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const ELASTIC: &str = "examples/elastic/next.xum";
const SCRIPT: &str = include_str!("../experiments/stage178/syntax/elastic.xumb");
const PLAN: &str = include_str!("../experiments/stage178/syntax/elastic.toml");
const JOBS: &str = include_str!("../experiments/stage178/dispatch.toml");

struct Case(PathBuf);

impl Case {
    fn new(name: &str, source: &str) -> Self {
        let root =
            std::env::temp_dir().join(format!("xumi calendar {name} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::copy(source, root.join("top.xum")).unwrap();
        Self(root)
    }

    fn run(&self, option: &str, text: &str, args: &[&str], code: i32) -> Value {
        fs::write(self.0.join("stimulus"), text).unwrap();
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args(["bench", "top.xum", option, "stimulus"])
            .args(args)
            .output()
            .unwrap();
        let result: Value = serde_json::from_slice(&output.stdout).unwrap();
        assert_eq!(
            output.status.code(),
            Some(code),
            "{result} {}",
            String::from_utf8_lossy(&output.stderr)
        );
        result
    }
}

impl Drop for Case {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn feedback_delivers_the_original_item_once_on_the_deadline() {
    let case = Case::new("elastic", ELASTIC);
    let report = case.run("--test", SCRIPT, &[], 0);
    assert_eq!(report, case.run("--plan", PLAN, &[], 0));
    assert_eq!(report["format"], "xumi-bench-v2");
    assert_eq!(report["steps"], 8);
    assert_eq!(report["checks"], json!([1, 1, 1, 1]));
    assert_eq!(
        report["scores"]["payload"],
        json!({"accepted":1,"delivered":1,"cancelled":0,"pending":0})
    );
    for (bin, first) in report["crosses"]["flow"]
        .as_array()
        .unwrap()
        .iter()
        .zip([4, 6, 8])
    {
        assert_eq!(bin["first"], first);
        assert_eq!(bin["hits"], 1);
    }
    let last = &report["trace"][7];
    assert_eq!(last["inputs"]["ready_out"], 1);
    assert_eq!(last["before"]["data_out"], 42);
    assert_eq!(last["after"]["valid_out"], 0);

    let early = SCRIPT.replace("timeout 4", "timeout 3");
    let fault = case.run("--test", &early, &[], 1);
    assert_eq!(fault["first"]["kind"], "timeout");
    assert_eq!(fault["first"]["tick"], 6);
    assert_eq!(fault["first"]["accepted_at"], 4);
    let unseen = SCRIPT.replacen("on rising(clk)", "stop clk on rising(clk)", 1);
    assert_eq!(case.run("--test", &unseen, &[], 5)["status"], "unknown");

    #[cfg(feature = "llvm-orc")]
    {
        let mut expected = report;
        expected["engine"] = json!("orc");
        assert_eq!(
            case.run("--test", SCRIPT, &["--engine", "orc"], 0),
            expected
        );
    }
    #[cfg(not(feature = "llvm-orc"))]
    assert!(case.run("--test", SCRIPT, &["--engine", "orc"], 2)["error"]
        .as_str()
        .unwrap()
        .contains("E_TARGET"));
}

#[test]
fn reordered_transactions_require_distinct_live_ids_and_replay_the_same_error() {
    let case = Case::new("reorder", "experiments/stage146/dispatcher.xum");
    let good = case.run("--plan", JOBS, &[], 0);
    assert_eq!(good["steps"], 24);
    assert_eq!(
        good["scores"]["work"],
        json!({"accepted":3,"delivered":2,"cancelled":1,"pending":0})
    );
    assert_eq!(good["trace"][19]["before"]["reply"], 17);
    assert_eq!(good["trace"][20]["source_step"], 27);

    let duplicate = JOBS.replace("value=34", "value=17");
    let fault = case.run("--plan", &duplicate, &[], 1);
    assert_eq!(fault["first"]["kind"], "duplicate_id");
    assert_eq!(fault["first"]["tick"], 13);
    let fifo = JOBS.replace("\"id\"", "\"fifo\"");
    let mut fault = case.run("--plan", &fifo, &["--shrink"], 1);
    assert_eq!(
        fault["first"],
        json!({"kind":"mismatch","score":"work","phase":5,
        "step":16,"tick":15,"source_step":16,"accepted_at":12,"expected":[17],"actual":[34]})
    );
    let reduced = &fault["reduced"];
    let n = reduced["steps"].as_u64().unwrap() as usize;
    assert!(n < 16);
    assert_eq!(reduced["trace"][n - 1]["inputs"]["ticket"], 34);
    assert_eq!(reduced["first"]["accepted_at"], 12);
    assert_eq!(reduced["first"]["source_step"], 16);
    let path = case.0.join("fault.json");
    let replay = ["--replay", "fault.json"];
    fs::write(&path, fault.to_string()).unwrap();
    assert_eq!(case.run("--plan", &fifo, &replay, 0)["reproduced"], true);
    fault["reduced"]["trace"][n - 1]["inputs"]["ticket"] = json!(17);
    fs::write(path, fault.to_string()).unwrap();
    assert_eq!(case.run("--plan", &fifo, &replay, 2)["status"], "error");
}

#[test]
fn stop_high_and_resume_on_a_falling_edge_without_losing_high_bits() {
    let case = Case::new("falling", ELASTIC);
    fs::write(
        case.0.join("top.xum"),
        "module data(in clk:clock,in rst_n:bit,in d:uint[257],out q:uint[257]){
          sync falling(clk) reset low(rst_n) {
            reg saved:uint[257]=0 next saved=d drive q=saved
          }
        }",
    )
    .unwrap();
    let high = num_bigint::BigUint::from(1u32) << 256usize;
    let source = format!(
        "clock clk period 3 high 2
      driver reset {{ drive rst_n=0 drive d=0 }}
      driver send {{ drive rst_n=1 drive d={high} }}
      phase 4 {{ use reset on falling(clk) expect after.q==0 }}
      phase 2 {{ use send expect after.q==0 }}
      phase 3 {{ use send stop clk expect after.q==0 }}
      phase 1 {{ use send on falling(clk) expect after.q=={high} }}
      phase 3 {{ use reset on falling(clk) expect before.q=={high} & after.q==0 }}"
    );
    let compact = case.run("--test", &source, &[], 0);
    assert!(compact.get("trace").is_none());
    assert_eq!(compact["checks"], json!([1, 2, 3, 1, 1]));
    let raw = format!("trace true {source}");
    let report = case.run("--test", &raw, &[], 0);
    assert_eq!(report["checks"], compact["checks"]);
    for row in &report["trace"].as_array().unwrap()[4..9] {
        assert_eq!(row["inputs"]["clk"], 1);
    }
    assert_eq!(report["trace"][9]["inputs"]["clk"], 0);
    assert_eq!(
        report["trace"][9]["after"]["q"].to_string(),
        high.to_string()
    );
}

#[test]
fn bind_concurrent_drivers_before_advancing_and_do_not_claim_unobserved_edges() {
    let case = Case::new("drivers", ELASTIC);
    let source = "clock clk period 2 high 1
        driver idle { drive valid_in=0 drive data_in=0 }
        driver block { drive ready_out=0 }
        phase 2 { use idle use block drive rst=1 on rising(clk) expect after.valid_out==0 }";
    let good = case.run("--test", source, &[], 0);
    for (from, to, reason) in [
        ("high 1", "high 2", "0 < high"),
        ("high 1", "high 1 first 0", "first > 0"),
        ("clock clk", "clock other", "clock inputs"),
        (
            "drive rst=1",
            "drive rst=1 drive clk=1",
            "duplicate drive for clock",
        ),
        (
            "use block",
            "use block drive ready_out=0",
            "duplicate drive for ready_out",
        ),
        ("use idle", "use idle use idle", "duplicate drive"),
        ("use idle", "use unknown", "unknown driver"),
        (
            "drive data_in=0",
            "drive data_in=prev.data_out",
            "first phase",
        ),
        (
            "drive data_in=0",
            "drive data_in=choose(0,256)",
            "does not fit",
        ),
        ("drive rst=1", "", "missing input rst"),
        ("on rising(clk)", "on falling(missing)", "unknown clock"),
        ("phase 2", "trace true phase 100001", "full trace"),
        ("phase 2", "phase 1073741825", "work budget"),
    ] {
        let bad = case.run("--test", &source.replace(from, to), &[], 2);
        assert!(bad["error"].as_str().unwrap().contains(reason), "{bad}");
    }
    let missed = source.replace("phase 2", "phase 1");
    assert_eq!(case.run("--test", &missed, &[], 3)["status"], "uncovered");
    let timed = missed.replace("expect", "until");
    assert_eq!(
        case.run("--test", &timed, &[], 1)["first"]["kind"],
        "timeout"
    );
    assert_eq!(
        case.run("--test", source, &["--plan", "other"], 2)["status"],
        "error"
    );
    assert_eq!(case.run("--test", source, &[], 0), good);
}
