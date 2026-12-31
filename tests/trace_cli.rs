use serde_json::{json, Value};
use std::{
    fs,
    process::{Command, Output},
};

fn run(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_xumi"))
        .args(args)
        .output()
        .unwrap()
}

fn success(args: &[&str]) -> Value {
    let out = run(args);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap()
}

fn rejected(args: &[&str], error: &str) {
    let out = run(args);
    assert!(!out.status.success() && out.stdout.is_empty());
    assert!(
        String::from_utf8_lossy(&out.stderr).contains(error),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
}

fn row<'a>(value: &'a Value, name: &str, sample: usize, phase: &str) -> &'a Value {
    value["rows"]
        .as_array()
        .unwrap()
        .iter()
        .find(|v| v["path"] == name && v["sample"] == sample && v["phase"] == phase)
        .unwrap()
}

#[test]
fn observations_before_and_after_do_not_alias() {
    let src = "experiments/stage109/guard.xum";
    let r = success(&[
        "trace",
        src,
        "--path",
        "closed",
        "--sample",
        "4",
        "--phase",
        "before",
        "--edge",
        "rising",
        "--expected",
        "1",
        "--actual",
        "0",
        "--json",
    ]);
    assert_eq!(r["scope"], "static_candidates");
    assert_eq!(r["rows"][0]["driver"]["line"], 8);
    assert_eq!(row(&r, "guard.isolated", 4, "before")["state"], "old");
    assert!(row(&r, "guard.isolated", 4, "before")
        .get("driver")
        .is_none());
    assert_eq!(row(&r, "guard.isolated", 3, "after")["driver"]["line"], 7);
    assert_eq!(r["stopped"], json!(["history"]));
    let dispatch = success(&[
        "trace",
        "experiments/stage118/cases/dispatch.xum",
        "--path",
        "retire_id",
        "--sample",
        "3",
        "--phase",
        "before",
        "--json",
    ]);
    assert_eq!(dispatch["rows"][0]["path"], "dispatch.retire_id");
    rejected(
        &[
            "trace", src, "--path", "closed", "--sample", "1", "--edge", "falling",
        ],
        "edge",
    );
}

#[test]
fn projected_bits_carry_and_memory_boundary() {
    let adder = "examples/adder/next.xum";
    let r = success(&[
        "trace", adder, "-P", "W=129", "--path", "sum_out", "--sample", "1", "--bit", "128",
        "--json",
    ]);
    assert_eq!(
        row(&r, "Adder.a", 1, "after")["bits"],
        "0x1ffffffffffffffffffffffffffffffff"
    );
    let r = success(&[
        "trace",
        adder,
        "--path",
        "a",
        "--sample",
        "1",
        "--bit",
        "4",
        "--direction",
        "downstream",
        "--json",
    ]);
    assert_eq!(row(&r, "Adder.sum_out", 1, "after")["bits"], "0xf0");
    assert_eq!(row(&r, "Adder.carry", 1, "after")["bits"], "0x1");
    let ram = "examples/storage/ram.xum";
    let r = success(&[
        "trace",
        ram,
        "--path",
        "q",
        "--sample",
        "3",
        "--expected",
        "255",
        "--actual",
        "0bx1x1x1x1",
        "--json",
    ]);
    assert_eq!(r["query"]["data_diff"], "0x0");
    assert_eq!(r["query"]["known_diff"], "0xaa");
    assert_eq!(r["stopped"], json!(["memory"]));
    assert_eq!(r["rows"][1]["boundary"]["mode"], "read_old");
    let read = success(&[
        "trace",
        ram,
        "--path",
        "result",
        "--sample",
        "3",
        "--direction",
        "downstream",
        "--bit",
        "6",
        "--json",
    ]);
    assert_eq!(row(&read, "Ram.q", 3, "after")["bits"], "0x40");
    rejected(
        &[
            "trace",
            ram,
            "--path",
            "q",
            "--sample",
            "3",
            "--expected",
            "255",
            "--actual",
            r#"{"known":85,"value":85}"#,
            "--bit",
            "0",
        ],
        "unchanged",
    );
}

#[test]
fn parent_child_and_gate_origins_reject_modified_maps() {
    let dir = std::env::temp_dir().join(format!("trace pair {}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let write = |name: &str, data: &Value| {
        let path = dir.join(name);
        fs::write(&path, data.to_string()).unwrap();
        path.into_os_string().into_string().unwrap()
    };
    let pair = [
        "experiments/round4/repair/sources/Pair.xum",
        "--lib",
        "experiments/round4/repair/sources/Slot.xum",
        "--lib",
        "experiments/round4/repair/sources/Join.xum",
    ];
    let ir = write(
        "pair.ir",
        &success(&[&pair[..], &["--emit", "ir"]].concat()),
    );
    let mut map = success(&[&pair[..], &["--emit", "netmap"]].concat());
    let net = write("map.json", &map);
    let query = [
        "--netmap", &net, "--path", "offer", "--sample", "3", "--json",
    ];
    let r = success(&[&["trace", ir.as_str()][..], &query].concat());
    assert_eq!(r, success(&[&["trace"][..], &pair, &query].concat()));
    let pin = row(&r, "Pair.merge.a_ok", 3, "after");
    assert_eq!(r["stopped"], json!(["history", "limit"]));
    assert_eq!(pin["driver"]["line"], 9);
    assert_eq!(pin["gates"]["name"], "a_ok");
    assert_eq!(
        row(&r, "Pair.aw.valid", 3, "after")["definition"],
        "Slot$W$8"
    );
    let f = success(&[
        "trace",
        &ir,
        "--path",
        "addr_in",
        "--sample",
        "3",
        "--phase",
        "before",
        "--direction",
        "downstream",
        "--bit",
        "4",
        "--json",
    ]);
    assert_eq!(row(&f, "Pair.addr_out", 4, "before")["bits"], "0x10");
    assert!(!f["rows"]
        .as_array()
        .unwrap()
        .iter()
        .any(|row| row["path"].as_str().unwrap().starts_with("Pair.w.")));
    map["definitions"]["Pair"]["instances"]["merge"]["pins"]["a_ok"]["references"] =
        json!(["w.full"]);
    write("map.json", &map);
    rejected(
        &[&["trace", ir.as_str()][..], &query].concat(),
        "E_STALE_MAP",
    );
    rejected(&[&["trace"][..], &pair, &query].concat(), "E_STALE_MAP");
    fs::remove_dir_all(&dir).unwrap();
}

#[cfg(all(feature = "named-data", feature = "static-generate"))]
#[test]
fn debug_views_retain_origins_without_inventing_a_gate_name() {
    let dir = std::env::temp_dir().join(format!("trace views {}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let write = |name: &str, data: &Value| {
        let path = dir.join(name);
        fs::write(&path, data.to_string()).unwrap();
        path.into_os_string().into_string().unwrap()
    };
    let source = ["experiments/stage144/Trial.xum", "-P", "N=4"];
    let mut data = success(&[&source[..], &["--emit", "ir"]].concat());
    let ir = write("view.json", &data);
    let map = write(
        "netmap.json",
        &success(&[&source[..], &["--emit", "netmap"]].concat()),
    );
    let query = [
        "--path",
        "row$gen$2",
        "--sample",
        "1",
        "--bit",
        "1",
        "--netmap",
        &map,
        "--json",
    ];
    let trace = success(&[&["trace", ir.as_str()][..], &query].concat());
    assert_eq!(trace, success(&[&["trace"][..], &source, &query].concat()));
    let view = row(&trace, "Trial.row$gen$1", 1, "after");
    assert_eq!(view["array_view"], true);
    assert_eq!(view["driver"]["line"], 15);
    assert!(view.get("gates").is_none());
    assert!(row(&trace, "Trial.lane$gen$0", 1, "after")["gates"]["name"].is_string());
    data["array_views"]["signals"]["row$gen$2"]["bind"] = json!(0);
    write("view.json", &data);
    rejected(&[&["trace", ir.as_str()][..], &query].concat(), "E_IR");
    fs::remove_dir_all(dir).unwrap();
}
