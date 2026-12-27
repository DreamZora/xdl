use serde_json::{json, Value};
use std::collections::BTreeMap;
use xdl::project::{Build, Project};

fn unit(text: &str) -> Build {
    Project::default()
        .build(
            &BTreeMap::from([("源\nunit.xdl".into(), text.into())]),
            "源\nunit.xdl",
            &Default::default(),
        )
        .unwrap()
}

fn slice<'a>(rtl: &'a str, point: &Value) -> &'a str {
    let index = |key: &str| point[key].as_u64().unwrap() as usize - 1;
    &rtl.lines().nth(index("line")).unwrap()[index("column")..index("end_column")]
}

#[test]
fn escaped_identifiers_casts_and_temporary_wires_use_real_coordinates() {
    let build = unit(
        "module always(in input: uint[8], out output: uint[9]) {
        drive output = ((input +% input) +% input) +& input
    }",
    );
    for comments in [true, false] {
        let map = build.rtl_map(comments, false).unwrap();
        let def = &map["definitions"]["always"];
        let output = &def["signals"]["output"];
        let drive = &output["drivers"]["drive"];
        assert_eq!(
            drive["references"],
            json!(["input", "input", "input", "input"])
        );
        assert_eq!(output["msb"], 8);
        for target in ["sv", "v"] {
            let rtl = build.rtl(target, comments, false).unwrap();
            assert_eq!(slice(&rtl, &def[target]), r"\always ");
            assert_eq!(slice(&rtl, &output[target]), r"\output ");
            let expression = slice(&rtl, &drive[target]);
            if target == "sv" {
                assert!(expression.starts_with("9'(8'(8'("));
            } else {
                for (name, wire) in def["generated"].as_object().unwrap() {
                    assert_eq!(slice(&rtl, &wire["v"]), name);
                    assert!(wire.get("sv").is_none());
                }
                assert_eq!(expression, "output$add_wide");
                assert_eq!(def["generated"]["output$add$2"]["msb"], 7);
            }
        }
    }
}

#[test]
fn state_and_generated_domain_logic_have_distinct_origins() {
    let latch = unit(include_str!("../examples/clocks/high.xdl"));
    let map = latch.rtl_map(true, false).unwrap();
    let drivers = &map["definitions"]["Transparent"]["signals"]["q"]["drivers"];
    assert_eq!(drivers["follow"]["references"], json!(["d"]));
    assert!(drivers.get("drive").is_none());
    let level = unit(include_str!("../examples/clocks/level.xdl"));
    let map = level.rtl_map(false, false).unwrap();
    let def = &map["definitions"]["LevelBridge"];
    assert_eq!(def["signals"]["sampled"]["synchronizer"]["input"], "held");
    let held = &def["signals"]["held"]["drivers"];
    for target in ["sv", "v"] {
        let text = level.rtl(target, false, false).unwrap();
        assert_eq!(slice(&text, &held["reset"][target]), "1'd0");
        assert_eq!(slice(&text, &held["next"][target]), "data_in");
        for name in ["xdl$sampled$meta", "xdl$dst$release", "xdl$dst$reset"] {
            assert_eq!(slice(&text, &def["generated"][name][target]), name);
        }
    }
}

#[test]
fn constraint_snapshot_outlives_project_and_includes_nonsemantic_edits() {
    let files = BTreeMap::from([(
        "top".into(),
        include_str!("../examples/counter/next.xdl").into(),
    )]);
    let mut project = Project::default();
    let mut compile = |text| {
        project
            .build_with_timing(&files, "top", &Default::default(), &[("board.xdlt", text)])
            .unwrap()
    };
    let a = compile("timing for Counter { clock clk = 10ns }");
    let b = compile("timing for Counter { clock clk = 10ns } // revised");
    drop(project);
    let map = a.rtl_map(false, false).unwrap();
    let changed = b.rtl_map(false, false).unwrap();
    assert_eq!(map["outputs"], changed["outputs"]);
    assert_eq!(map["timing"], changed["timing"]);
    assert_ne!(map["timing_files"], changed["timing_files"]);
    assert_eq!(
        b.verify_rtl_map(&map, false, false).unwrap_err().code,
        "E_STALE_MAP"
    );
    a.verify_rtl_map(&map, false, false).unwrap();
}
#[cfg(feature = "experimental-word-ops")]
#[test]
fn direct_maps_record_each_word_wire_exactly_once() {
    let build = unit(
        "module Shift(in x:uint[7],in k:uint[4],out q:uint[14]) {
        drive q=repeat(sar(x,k),2)
    }",
    );
    for comments in [false, true] {
        let map = build.netmap(comments).unwrap();
        let def = &map["definitions"]["Shift"];
        let signals = def["signals"].as_object().unwrap();
        assert!(signals.keys().any(|n| n.starts_with("xdl$repeat$")));
        for target in ["rtlil", "gates"] {
            let rtl = build.rtl(target, comments, false).unwrap();
            let extra = def["netlists"][target]["wires"].as_object().unwrap();
            let mut seen = std::collections::BTreeSet::new();
            for (name, datum) in signals {
                let site = &datum[target];
                let line = site["line"].as_u64().unwrap() as usize;
                let source = rtl.lines().nth(line - 1).unwrap();
                assert!(source.ends_with(&format!("\\{name}")));
                assert!(!extra.contains_key(name), "{name} in both map sections");
                assert!(seen.insert(line));
            }
            for wire in extra.values() {
                assert!(seen.insert(wire["line"].as_u64().unwrap() as usize));
            }
            assert_eq!(
                seen.len(),
                rtl.lines()
                    .filter(|l| l.trim_start().starts_with("wire "))
                    .count()
            );
        }
    }
}
