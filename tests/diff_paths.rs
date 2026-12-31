//! Black-box checks for the structural metrics in xumi diff --json.
use serde_json::{json, Value};
use std::fs;
use std::process::Command;

fn compare(args: &[&str]) -> Value {
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("diff")
        .args(args)
        .arg("--json")
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    serde_json::from_slice(&output.stdout).unwrap()
}

#[test]
fn shared_steps_count_twice_and_mixed_ages_are_unknown() {
    let dir = std::env::temp_dir().join(format!("xumi-diff-paths-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let top = dir.join("pipeline.xum");
    let leaf = dir.join("stage.xum");
    fs::write(
        &top,
        "module pipeline(in c:clock,in rst:bit,in d:uint[4],in sel:bit,
            out q:uint[4],out pair:uint[8],out mixed:uint[4],out zero:bit) {
            sync rising(c) reset high(rst) {
                inst second = stage(c=c,rst=rst,x=first.y)
                inst first = stage(c=c,rst=rst,x=d)
                drive q = (second.y +% 1) +% 1
                drive pair = cat(first.y,first.y)
                drive mixed = sel ? d : first.y
                drive zero = 0
            }
        }",
    )
    .unwrap();
    fs::write(
        &leaf,
        "module stage(in c:clock,in rst:bit,in x:uint[4],out y:uint[4]) {
            sync rising(c) reset high(rst) {
                reg r:uint[4]=0
                next r=x +% 1
                drive y=r
            }
        }",
    )
    .unwrap();
    let path = top.to_str().unwrap();
    let diff = compare(&[path, path, "--lib", leaf.to_str().unwrap()]);
    fs::remove_dir_all(dir).unwrap();
    let stats = &diff["new"]["metrics"];
    assert_eq!(stats["instances"], 2);
    assert_eq!(stats["definitions"], 2);
    assert_eq!(stats["register_bits"], 8);
    assert_eq!(stats["logic_ops"], 5);
    assert_eq!(stats["comb_depth"], 2);
    assert_eq!(
        diff["new"]["outputs"],
        json!({
            "pair":{"depth":0,"latency":1}, "q":{"depth":2,"latency":2},
            "mixed":{"depth":1,"latency":null}, "zero":{"depth":0,"latency":null}
        })
    );
}

#[test]
fn feedback_and_crossings_do_not_imply_fixed_delivery() {
    let diff = compare(&["examples/counter/next.xum", "examples/clocks/level.xum"]);
    assert_eq!(diff["old"]["outputs"]["value"]["latency"], Value::Null);
    let new = &diff["new"];
    assert_eq!(new["metrics"]["register_bits"], 1);
    assert_eq!(new["metrics"]["synchronizer_bits"], 2);
    assert_eq!(new["metrics"]["reset_release_bits"], 2);
    assert_eq!(new["outputs"]["held_out"]["latency"], 1);
    assert_eq!(new["outputs"]["seen_out"]["latency"], Value::Null);
}

#[test]
fn separate_memory_words_read_state_and_latches() {
    let diff = compare(&[
        "examples/storage/ram.xum",
        "examples/storage/rom.xum",
        "--new",
        "--image",
        "CODE=examples/storage/rom.hex",
    ]);
    let ram = &diff["old"]["metrics"];
    assert_eq!(ram["ram_bits"], 40);
    assert_eq!(ram["read_register_bits"], 8);
    assert_eq!(ram["register_bits"], 0);
    assert_eq!(diff["old"]["outputs"]["q"]["latency"], Value::Null);
    let rom = &diff["new"]["metrics"];
    assert_eq!(rom["rom_bits"], 24);
    assert_eq!(rom["read_register_bits"], 0);
    let latch = compare(&["examples/clocks/high.xum", "examples/clocks/low.xum"]);
    assert_eq!(latch["old"]["metrics"]["latch_bits"], 1);
    assert_eq!(latch["old"]["outputs"]["q"]["latency"], Value::Null);
}
