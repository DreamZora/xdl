//! Exercise the standalone command, including deterministic reductions and
//! cases that look green if coverage, cancellation or high limbs are ignored.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const SOURCE: &str = "experiments/stage146/dispatcher.xum";
const PLAN: &str = include_str!("../experiments/stage146/return.toml");

struct Case(PathBuf);

impl Case {
    fn new(name: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xumi bench {name} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::copy(SOURCE, root.join("top.xum")).unwrap();
        Self(root)
    }

    fn run(&self, text: &str, args: &[&str], code: i32) -> Value {
        fs::write(self.0.join("script.toml"), text).unwrap();
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args(["bench", "top.xum", "--plan", "script.toml"])
            .args(args)
            .output()
            .unwrap();
        let report: Value = serde_json::from_slice(&output.stdout).unwrap();
        assert_eq!(
            output.status.code(),
            Some(code),
            "{} {:?} {}",
            report["status"],
            report["error"],
            String::from_utf8_lossy(&output.stderr)
        );
        report
    }
}

impl Drop for Case {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn repeated_draws_preserve_cross_counts_and_feedback() {
    let case = Case::new("react");
    let good = case.run(PLAN, &[], 0);
    assert_eq!(
        good["scores"]["work"],
        json!({"accepted":51,"delivered":49,"cancelled":2,"pending":0})
    );
    assert_eq!(
        good["crosses"]["turnaround"][2],
        json!({"values":[1,0],"hits":16,"first":12})
    );
    for pair in good["trace"].as_array().unwrap()[14..153].windows(2) {
        let now = &pair[1]["inputs"];
        assert_eq!(now["ticket"], pair[0]["after"]["reply"]);
        assert_eq!(now["ack"], pair[0]["after"]["done"]);
    }
    let alt = case.run(&PLAN.replace("seed = 146", "seed = 147"), &[], 0);
    assert_ne!(good["trace"], alt["trace"]);
    assert_eq!(case.run(PLAN, &[], 0), good);
    #[cfg(feature = "llvm-orc")]
    {
        let mut expected = good;
        expected["engine"] = json!("orc");
        assert_eq!(case.run(PLAN, &["--engine", "orc"], 0), expected);
    }
    #[cfg(not(feature = "llvm-orc"))]
    assert!(case.run(PLAN, &["--engine", "orc"], 2)["error"]
        .as_str()
        .unwrap()
        .contains("E_TARGET"));
}

#[test]
fn reduction_preserves_the_original_first_fault_and_reexecutes_the_plan() {
    let case = Case::new("replay");
    let plan = PLAN.replace("\"any\"", "\"fifo\"");
    let mut report = case.run(&plan, &["--shrink"], 1);
    assert_eq!(report["steps"], 12);
    let reduced = &report["reduced"];
    assert_eq!(reduced["steps"], 4);
    assert_eq!(
        reduced["first"],
        json!({"step":4,"source_step":12,"score":"work","kind":"mismatch","accepted_at":10,"expected":[17],"actual":[34]})
    );
    assert_eq!(reduced["trace"][3]["inputs"]["ticket"], 34);
    let saved = case.0.join("failure.json");
    fs::write(&saved, report.to_string()).unwrap();
    let replay = ["--replay", "failure.json"];
    assert_eq!(case.run(&plan, &replay, 0)["reproduced"], true);
    assert_eq!(case.run(PLAN, &replay, 2)["status"], "error");
    // A duplicate field must not defeat comparison by retaining only the
    // last value, even if the hidden one is nested in the reduced trace.
    let duplicate = report
        .to_string()
        .replacen(r#""ticket":34"#, r#""ticket":35,"ticket":34"#, 1);
    fs::write(&saved, duplicate).unwrap();
    assert!(case.run(&plan, &replay, 2)["error"]
        .as_str()
        .unwrap()
        .contains("duplicate JSON key"));
    report["reduced"]["trace"][3]["inputs"]["ticket"] = json!(35);
    fs::write(&saved, report.to_string()).unwrap();
    assert_eq!(case.run(&plan, &replay, 2)["status"], "error");
}

#[test]
fn bind_all_alternatives_and_do_not_count_unobserved_results() {
    let case = Case::new("conditions");
    for (from, to, reason) in [
        ("else=0", "else=2", "does not fit"),
        ("prev.done", "in.done", "unavailable pin"),
        ("prev.reply", "prev.done", "expected 8 bits"),
        ("101,249", "249,101", "minimum exceeds"),
        ("0,1,1]", " ]", "empty choice"),
        ("cycles = 128", "cycles = 100000", "limit"),
        ("[1,1]]", "[1,0]]", "duplicate cross bin"),
        ("ticket=0", "ticket=\"prev.value\"", "first phase"),
        ("value=0", "value=0, value=0", "duplicate key"),
        ("before.reply", "before.retired", "bits"),
    ] {
        let bad = case.run(&PLAN.replacen(from, to, 1), &[], 2);
        let error = bad["error"].as_str().unwrap();
        assert!(
            error.contains("E_BENCH") && error.contains(reason),
            "{error}"
        );
    }
    let checks = PLAN.split_once("[[score]]").unwrap().1;
    let idle = format!(
        "{}[[score]]{checks}",
        PLAN.split_once("# The first job").unwrap().0
    );
    assert_eq!(case.run(&idle, &[], 3)["status"], "uncovered");
    let no_reset = format!(
        "{}[[score]]{checks}",
        PLAN.rsplit_once("[[phase]]").unwrap().0
    );
    let incomplete = case.run(&no_reset, &[], 3);
    assert_eq!(incomplete["status"], "incomplete");
    assert_eq!(incomplete["scores"]["work"]["pending"], 1);
    let filtered = format!("{PLAN}\nwhen={{\"in.flush\"=1}}\n");
    let result = case.run(&filtered, &[], 3);
    assert_eq!(result["status"], "uncovered");
    assert_eq!(result["crosses"]["turnaround"][1]["first"], Value::Null);
}

#[test]
fn wide_random_feedback_and_identical_tuples_obey_reset_and_old_value_sampling() {
    let case = Case::new("wide");
    fs::write(
        case.0.join("top.xum"),
        "module echo(in c:clock,in reset_n:bit,in tag:bit,in push:bit,
        in word_in:uint[257],out word_out:uint[257],out present:bit,out tag_out:bit){
        sync falling(c) reset low(reset_n) {
            reg held:uint[257]=0
            reg busy:bit=0
            reg id:bit=0
            next busy=push
            next held=word_in
            next id=tag
            drive present=busy
            drive word_out=held
            drive tag_out=id
        }
    }",
    )
    .unwrap();
    let high = num_bigint::BigUint::from(1u32) << 256usize;
    let script = format!(
        r#"
seed=1234
[[phase]]
cycles=1
drive={{reset_n=0,tag=0,push=0,word_in=0}}
[[phase]]
cycles=4
drive={{reset_n=1,tag=1,push=1,word_in={{range=["{high}","{high}"]}}}}
[[phase]]
cycles=30
drive={{reset_n=1,tag="prev.tag",push=1,word_in={{range=["{high}","{}"]}}}}
[[phase]]
cycles=1
drive={{reset_n=1,tag=0,push=0,word_in="prev.word_out"}}
[[score]]
name="multi"
order="any"
accept={{"in.push"=1}}
deliver={{"before.present"=1}}
expected=["in.tag","in.word_in"]
actual=["before.tag_out","before.word_out"]
[[score]]
name="ordered"
accept={{"in.push"=1}}
deliver={{"before.present"=1}}
expected=["in.word_in"]
actual=["before.word_out"]
"#,
        (&high << 1usize) - 1u32
    );
    let good = case.run(&script, &[], 0);
    assert_eq!(good["scores"]["multi"]["delivered"], 34);
    assert_eq!(good["scores"]["multi"], good["scores"]["ordered"]);
    assert_eq!(
        good["trace"][1]["after"]["word_out"].to_string(),
        high.to_string()
    );
    for row in &good["trace"].as_array().unwrap()[5..35] {
        let word = row["after"]["word_out"]
            .to_string()
            .parse::<num_bigint::BigUint>()
            .unwrap();
        assert_eq!(word.bits(), 257);
        assert_eq!(row["inputs"]["tag"], 1);
    }
    #[cfg(feature = "llvm-orc")]
    {
        let compiled = case.run(&script, &["--engine", "orc"], 0);
        assert_eq!(compiled["trace"], good["trace"]);
    }
}

#[test]
fn too_many_wide_rows_are_rejected_before_expansion() {
    let case = Case::new("budget");
    fs::write(case.0.join("top.xum"),
        "module pipe(in clk:clock,in rst:bit,in a:uint[65536],out q:uint[65536]) {
           sync rising(clk) reset high(rst) { reg word_q:uint[65536]=0 next word_q=a drive q=word_q }
        }").unwrap();
    let script = r#"
seed=1
[[phase]]
cycles=3000
drive={rst=1,a=0}
[[score]]
name="all"
accept={"in.rst"=0}
deliver={"in.rst"=0}
expected=["in.a"]
actual=["before.q"]
"#;
    let failed = case.run(script, &[], 2);
    assert!(
        failed["error"].as_str().unwrap().contains("64 MiB"),
        "{failed}"
    );
    let ok = case.run(&script.replace("cycles=3000", "cycles=2"), &[], 3);
    assert_eq!(ok["status"], "uncovered");
}
