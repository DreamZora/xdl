//! Use the existing one-shot outputs and actual RTL positions as independent
//! checks on single-target map delivery.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

struct Work(PathBuf);

impl Work {
    fn new(label: &str) -> Self {
        let dir =
            std::env::temp_dir().join(format!("xumi-map-pair-{}-{label}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    fn run(&self, args: &[&str], error: Option<&str>) -> Vec<u8> {
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args(args)
            .output()
            .unwrap();
        let why = String::from_utf8(output.stderr).unwrap();
        match error {
            Some(code) => assert!(
                output.status.code() == Some(1) && output.stdout.is_empty() && why.contains(code),
                "{args:?}: {why}"
            ),
            None => assert!(output.status.success() && why.is_empty(), "{args:?}: {why}"),
        }
        output.stdout
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn one_dialect_matches_the_original_rtl_and_dual_map() {
    let w = Work::new("trace");
    fs::write(
        w.0.join("top.xum"),
        include_str!("../examples/mapping/TraceTop.xum"),
    )
    .unwrap();
    fs::write(
        w.0.join("lane.xum"),
        include_str!("../examples/mapping/TraceLane.xum"),
    )
    .unwrap();
    let args = ["top.xum", "--lib", "lane.xum", "-P", "RIGHT_STEP=2"];
    for (target, other) in [("sv", "v"), ("v", "sv")] {
        let mut opts = args.to_vec();
        if target == "v" {
            opts.push("--no-source-comments");
        }
        let output = format!("top.{target}");
        let path = format!("{output}.map.json");
        let mut emit = opts.clone();
        emit.extend(["--emit", target]);
        let expected = w.run(&emit, None);
        emit.extend(["--map", "-o", &output]);
        assert!(w.run(&emit, None).is_empty());
        assert_eq!(fs::read(w.0.join(&output)).unwrap(), expected);
        let current: Value = serde_json::from_slice(&fs::read(w.0.join(&path)).unwrap()).unwrap();
        let dual: Value =
            serde_json::from_slice(&w.run(&[opts.as_slice(), &["--emit", "map"]].concat(), None))
                .unwrap();
        assert_eq!(dual["format"], "xumi-rtl-map-v1");
        assert_eq!(current["format"], "xumi-rtl-target-map-v1");
        assert_eq!(current["target"], target);
        assert_eq!(current["outputs"][target], dual["outputs"][target]);
        assert_eq!(current["outputs"].as_object().unwrap().len(), 1);
        assert_eq!(current["paths"]["TraceTop.right"], "TraceLane$STEP$2");
        let drive = &current["definitions"]["TraceTop"]["signals"]["a"]["drivers"]["drive"];
        assert!(drive.get(other).is_none());
        let pos = &drive[target];
        let index = |field: &str| pos[field].as_u64().unwrap() as usize - 1;
        let line = std::str::from_utf8(&expected)
            .unwrap()
            .lines()
            .nth(index("line"))
            .unwrap();
        assert_eq!(&line[index("column")..index("end_column")], "left$value");

        opts.extend(["--verify-map", &path]);
        let wrong = format!("--verify-{other}");
        let mismatch = [wrong.as_str(), output.as_str()];
        w.run(&[opts.as_slice(), &mismatch].concat(), Some("E_STALE_MAP"));
        let right = format!("--verify-{target}");
        opts.extend([right.as_str(), &output]);
        let receipt: Value = serde_json::from_slice(&w.run(&opts, None)).unwrap();
        assert_eq!(receipt["verified"], json!(["map", target]));
        fs::write(w.0.join(&output), "changed").unwrap();
        w.run(&opts, Some("E_STALE_RTL"));
        let mut stale = current;
        stale["definitions"]["TraceTop"]["signals"]["a"][target]["line"] = json!(0);
        fs::write(w.0.join(&path), stale.to_string()).unwrap();
        w.run(&opts, Some("E_STALE_MAP"));
    }
}

#[test]
fn conflicting_modes_and_failed_render_never_leave_a_pair() {
    let w = Work::new("mode");
    for extra in [
        &[][..],
        &["-o", "-"],
        &["-o", "a", "-o", "b"],
        &["-o", "a", "--session"],
        &["-o", "a", "--emit", "map"],
        &["-o", "a", "--emit", "rtlil"],
        &["-o", "a", "--events", "-"],
        &["-o", "a", "--device", "lab"],
        &["-o", "a", "--verify-map", "other"],
    ] {
        w.run(
            &[&["missing.xum", "--map"][..], extra].concat(),
            Some("--map"),
        );
    }
    assert_eq!(fs::read_dir(&w.0).unwrap().count(), 0);
    fs::write(
        w.0.join("both.xum"),
        include_str!("../examples/clocks/both.xum"),
    )
    .unwrap();
    let mut args = vec!["both.xum", "--map", "-o", "both.sv"];
    w.run(&args, Some("E_TARGET"));
    assert_eq!(fs::read_dir(&w.0).unwrap().count(), 1);
    args.push("--sim-rtl");
    w.run(&args, None);
    let map: Value =
        serde_json::from_slice(&fs::read(w.0.join("both.sv.map.json")).unwrap()).unwrap();
    assert_eq!(map["target"], "sv");
    assert_eq!(map["options"]["sim_rtl"], true);
}

#[test]
fn neither_file_can_clobber_existing_content_and_failures_can_be_retried() {
    let w = Work::new("retry");
    let source = "module Top(in d:bit, out q:bit) { drive q=d }";
    fs::write(w.0.join("top.xum"), source).unwrap();
    let args = ["top.xum", "--emit", "rtl", "--map", "-o", "out.sv"];
    let rtl = w.0.join("out.sv");
    let map = w.0.join("out.sv.map.json");
    fs::hard_link(w.0.join("top.xum"), &map).unwrap();
    w.run(&args, Some("out.sv.map.json"));
    assert_eq!(fs::read_to_string(&map).unwrap(), source);
    assert!(!rtl.exists());
    fs::remove_file(&map).unwrap();
    fs::write(&rtl, "manual").unwrap();
    w.run(&args, Some("out.sv"));
    assert_eq!(fs::read_to_string(&rtl).unwrap(), "manual");
    assert!(!map.exists());
    // The original -o command may still replace its independent output.
    w.run(&["top.xum", "-o", "out.sv"], None);
    let original = fs::read(&rtl).unwrap();
    fs::remove_file(&rtl).unwrap();
    w.run(&args, None);
    assert_eq!(fs::read(rtl).unwrap(), original);
    assert!(map.is_file());
}

#[test]
fn neither_file_may_block_an_absent_library_candidate() {
    let w = Work::new("roots");
    fs::write(
        w.0.join("top.xum"),
        "import logic as L\nmodule Top(in d:bit,out y:bit) { inst u=L.Buffer(d=d) drive y=u.y }",
    )
    .unwrap();
    fs::create_dir(w.0.join("lib")).unwrap();
    fs::write(
        w.0.join("lib/logic.xum"),
        r#"library Data { export Buffer from "Buffer.xum" }"#,
    )
    .unwrap();
    fs::write(
        w.0.join("lib/Buffer.xum"),
        "module Buffer(in d:bit,out y:bit) {drive y=d}",
    )
    .unwrap();
    for missing in ["a.sv", "a.sv.map.json"] {
        w.run(
            &[
                "top.xum",
                "--library-root",
                "lib",
                "--library-root",
                missing,
                "--map",
                "-o",
                "a.sv",
            ],
            Some("candidate"),
        );
        assert!(!w.0.join("a.sv").exists());
        assert!(!w.0.join("a.sv.map.json").exists());
    }
}
