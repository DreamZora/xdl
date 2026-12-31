//! Interleave by row, not narrow-word address. An arbitration loss and a
//! collision of enabled grains are different observations.
#![cfg(feature = "native")]
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Temp(PathBuf);

impl Temp {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "xumi-layout-{}-{}",
            std::process::id(),
            std::thread::current().name().unwrap()
        ));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn generate(&self, policy: &str, readers: usize, writers: usize, depth: usize) -> Output {
        let spec = format!(
            "module='table_bank'\ndepth={depth}\nread_width=8\nwrite_width=8\nmask_grain=4\n\
             policy='{policy}'\nreaders={readers}\nwriters={writers}\n"
        );
        fs::write(self.0.join("plan.toml"), spec).unwrap();
        self.run(&["memory", "generate", "plan.toml", "--out", policy])
    }

    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .args(args)
            .output()
            .unwrap()
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn ok(output: Output) -> String {
    assert!(output.status.success(), "{output:?}");
    String::from_utf8(output.stdout).unwrap()
}

#[test]
fn policy_rejections_and_odd_bank_inventory() {
    let tmp = Temp::new();
    for (policy, r, w, d, reason) in [
        ("single", 2, 1, 5, "readers"),
        ("replicate", 1, 1, 5, "readers"),
        ("banked", 2, 2, 1, "depth"),
        ("banked", 1, 1, 5, "writers"),
        ("replicate", 2, 2, 5, "writers"),
    ] {
        let bad = tmp.generate(policy, r, w, d);
        assert_eq!(bad.status.code(), Some(1));
        let err = String::from_utf8(bad.stderr).unwrap();
        assert!(
            err.contains("E_MEMORY_PLAN") && err.contains(reason),
            "{err}"
        );
        assert!(!tmp.0.join(policy).exists());
    }
    for (policy, r, w, depths) in [
        ("single", 1, 1, vec![5]),
        ("replicate", 3, 1, vec![5, 5, 5]),
        ("banked", 2, 2, vec![3, 3, 2, 2]),
    ] {
        let generated: Value = serde_json::from_str(&ok(tmp.generate(policy, r, w, 5))).unwrap();
        assert_eq!(generated["ram_bits"], 40 * r);
        assert_eq!(generated["banks"], depths.len());
        let report = ok(tmp.run(&["memory", &format!("{policy}/table_bank.xum")]));
        let report: Value = serde_json::from_str(&report).unwrap();
        let actual = report["banks"]
            .as_array()
            .unwrap()
            .iter()
            .map(|bank| bank["depth"].as_u64().unwrap())
            .collect::<Vec<_>>();
        assert_eq!(actual, depths);
        let matched = ok(tmp.run(&[
            "memory",
            &format!("{policy}/table_bank.xum"),
            "--check",
            &format!("{policy}/table_bank.json"),
        ]));
        assert_eq!(
            serde_json::from_str::<Value>(&matched).unwrap()["checked"],
            depths.len()
        );
    }
}

#[test]
fn banking_does_not_rotate_priority_on_a_double_grant() {
    let tmp = Temp::new();
    ok(tmp.generate("banked", 1, 2, 5));
    // Before and after use identical pins; the post-edge grant describes
    // what would be accepted *next*, not what was committed this edge.
    let mut trace = String::new();
    for (i, (ra, re, wa, wb, data, mask, grant, next_grant, collision, old, new)) in [
        (0, 0, 0, 0, 0, 15, 0, 0, 0, 0, 0),
        (0, 0, 4, 3, 0xcdab, 15, 3, 3, 0, 0, 0), // even row 4 and odd row 3
        (4, 1, 4, 2, 0x2222, 15, 1, 2, 0, 0, 0xab), // distinct rows, both even
        (3, 1, 4, 3, 0xb3a4, 15, 3, 3, 0, 0xab, 0xcd), // B keeps priority
        (4, 1, 4, 4, 0x0102, 5, 2, 1, 1, 0xcd, 0xa4), // conflicting lower nibbles
        (4, 1, 4, 4, 0x3344, 9, 1, 2, 0, 0xa4, 0xa1), // disjoint but one port
        (4, 1, 7, 5, 0, 15, 0, 0, 0, 0xa1, 0xa4), // both out of range
    ]
    .into_iter()
    .enumerate()
    {
        for (clk, g, q) in [(0, grant, old), (1, next_grant, new)] {
            let mut row = json!({"inputs":{"clk":clk,"rst":usize::from(i==0),"re":re,"ra":ra,"we":3,"wa":wa+(wb<<3),"data":data,"mask":mask}});
            if i != 0 || clk != 0 {
                row["expect"] = json!({"grant":g,"collision":collision,"q":q});
            }
            trace.push_str(&row.to_string());
            trace.push('\n');
        }
    }
    fs::write(tmp.0.join("ticks.jsonl"), trace).unwrap();
    let report = ok(tmp.run(&["banked/table_bank.xum", "--events", "ticks.jsonl"]));
    let summary: Value = serde_json::from_str(report.lines().last().unwrap()).unwrap();
    assert_eq!(summary["checked"], 13);
}
