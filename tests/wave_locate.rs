//! Query positions in the actual generated text, never positions read from
//! the map being tested. See experiments/stage177/locate.md.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const TOP: &str = include_str!("../examples/mapping/TraceTop.xum");
const LANE: &str = include_str!("../examples/mapping/TraceLane.xum");
const SOURCE: &[&str] = &["top.xum", "--lib", "lane.xum"];

struct Work(PathBuf);

impl Work {
    fn new(label: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xumi locate {label} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::write(root.join("top.xum"), TOP).unwrap();
        fs::write(root.join("lane.xum"), LANE).unwrap();
        Self(root)
    }

    fn run(&self, args: &[&str], error: Option<&str>) -> Vec<u8> {
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .args(args)
            .current_dir(&self.0)
            .output()
            .unwrap();
        let diagnostic = String::from_utf8(output.stderr).unwrap();
        match error {
            Some(code) => assert!(
                output.status.code() == Some(1)
                    && output.stdout.is_empty()
                    && diagnostic.contains(code),
                "{args:?}: {diagnostic}"
            ),
            None => assert!(
                output.status.success() && diagnostic.is_empty(),
                "{args:?}: {diagnostic}"
            ),
        }
        output.stdout
    }

    fn emit(&self, args: &[&str], target: &str) -> String {
        self.run(&[args, &["--emit", target, "-o", target]].concat(), None);
        fs::read_to_string(self.0.join(target)).unwrap()
    }

    fn locate(&self, args: &[&str], target: &str, map: &str, at: &[&str]) -> Value {
        let cmd = [
            &["wave", "locate"][..],
            args,
            &["--map", map, "--target", target, "--rtl", target],
            at,
        ]
        .concat();
        let report: Value = serde_json::from_slice(&self.run(&cmd, None)).unwrap();
        assert_eq!(report["format"], "xumi-wave-location-v1");
        report
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn find(text: &str, needle: &str) -> (String, usize) {
    let (line, pos) = text
        .lines()
        .enumerate()
        .find_map(|(i, row)| row.find(needle).map(|offset| (i + 1, offset + 1)))
        .unwrap_or_else(|| panic!("{needle:?} missing in output:\n{text}"));
    (line.to_string(), pos)
}

#[test]
fn byte_sites_keep_sibling_instances_and_distinct_pins() {
    let work = Work::new("rtl");
    for target in ["sv", "v"] {
        let mut args = SOURCE.to_vec();
        if target == "v" {
            args.push("--no-source-comments");
        }
        work.emit(&args, "map");
        let text = work.emit(&args, target);
        let query = |at: &[&str]| work.locate(&args, target, "map", at);
        let header = ["--line", "1", "--column", "8"];
        let both = query(&header);
        assert_eq!(both["status"], "ambiguous");
        assert_eq!(both["definition"], "TraceLane$STEP$1");
        assert_eq!(
            both["instances"],
            json!(["TraceTop.left", "TraceTop.right"])
        );
        assert_eq!(both["matches"][0]["source"]["file"], "lane.xum");
        let right = query(&[&header[..], &["--instance", "TraceTop.right"]].concat());
        assert_eq!(right["status"], "unique");
        assert_eq!(right["instances"], json!(["TraceTop.right"]));

        let (line, column) = find(&text, "assign a = left$value;");
        let column = column + "assign a = ".len();
        let drive = query(&["--line", &line, "--column", &column.to_string()]);
        assert_eq!(drive["status"], "unique");
        let hit = &drive["matches"][0];
        assert_eq!(hit["object"], json!(["signals", "a", "drivers", "drive"]));
        assert_eq!(hit["source"]["line"], 9);
        assert_eq!(hit["source"]["file"], "top.xum");
        assert_eq!(hit["precision"], "bytes");
        let semicolon = (column + "left$value".len()).to_string();
        assert_eq!(
            query(&["--line", &line, "--column", &semicolon])["status"],
            "unmapped"
        );

        let (line, dot) = find(&text, ".data(data_b)");
        assert_eq!(query(&["--line", &line])["status"], "ambiguous");
        let pin = query(&["--line", &line, "--column", &(dot + 1).to_string()]);
        assert_eq!(pin["status"], "unique");
        assert_eq!(
            pin["matches"][0]["object"],
            json!(["instances", "right", "pins", "data"])
        );
        assert_eq!(pin["matches"][0]["source"]["line"], 8);
        let (end, _) = find(&text, "endmodule");
        assert_eq!(query(&["--line", &end])["status"], "unmapped");
    }
}

#[test]
fn netlists_keep_overlapping_driver_and_cell_positions() {
    let work = Work::new("il");
    work.emit(SOURCE, "netmap");
    for (target, flop) in [("rtlil", "cell $sdff "), ("gates", "cell $_SDFF_")] {
        let text = work.emit(SOURCE, target);
        let (line, _) = find(&text, r"connect \a \left$value");
        let drive = work.locate(
            SOURCE,
            target,
            "netmap",
            &["--line", &line, "--column", "2"],
        );
        assert_eq!(drive["status"], "unique");
        assert_eq!(drive["matches"][0]["source"]["line"], 9);
        assert_eq!(drive["matches"][0]["precision"], "line");
        let (line, _) = find(&text, flop);
        let result = work.locate(
            SOURCE,
            target,
            "netmap",
            &["--line", &line, "--instance", "TraceTop.left"],
        );
        assert_eq!(result["status"], "ambiguous");
        let hits = result["matches"].as_array().unwrap();
        assert!(hits
            .iter()
            .any(|h| h["object"][2] == "cells" && h["source"]["line"] == 6));
        for (role, origin) in [("reset", 6), ("next", 10)] {
            assert!(hits.iter().any(|h| h["object"]
                == json!(["signals", "count", "drivers", role])
                && h["precision"] == "lines"
                && h["source"]["line"] == origin));
        }
    }
    fs::write(
        work.0.join("ram.xum"),
        include_str!("../examples/storage/ram.xum"),
    )
    .unwrap();
    let args = &["ram.xum"];
    work.emit(args, "netmap");
    let text = work.emit(args, "gates");
    let (line, _) = find(&text, r"wire width 8 \xumi$cells$2");
    let result = work.locate(args, "gates", "netmap", &["--line", &line]);
    assert!(result["matches"]
        .as_array()
        .unwrap()
        .iter()
        .any(
            |h| h["object"] == json!(["memories", "cells", "gates", "words", "2"])
                && h["source"]["line"] == 9
        ));
}

#[test]
fn stale_locations_and_mixed_rtl_never_leak_a_guess() {
    let work = Work::new("stale");
    work.run(
        &[SOURCE, &["--emit", "sv", "--map", "-o", "sv"]].concat(),
        None,
    );
    let path = work.0.join("sv.map.json");
    let original = fs::read_to_string(&path).unwrap();
    let args = [
        &["wave", "locate"][..],
        SOURCE,
        &[
            "--map",
            "sv.map.json",
            "--target",
            "sv",
            "--rtl",
            "sv",
            "--line",
            "1",
        ],
    ]
    .concat();
    for (options, code) in [
        (&["--column", "0"][..], "E_LOCATION"),
        (&["--column", "9999"], "E_LOCATION"),
        (&["--instance", "TraceTop.none"], "E_INSTANCE"),
        (&["--instance", "TraceTop"], "E_INSTANCE"),
        (&["-P", "RIGHT_STEP=2"], "E_STALE_MAP"),
    ] {
        work.run(&[args.as_slice(), options].concat(), Some(code));
    }
    let mut wrong: Value = serde_json::from_str(&original).unwrap();
    wrong["definitions"]["TraceTop"]["sv"]["line"] = json!(777);
    for (contents, reason) in [
        (wrong.to_string(), "E_STALE_MAP"),
        (
            original.replacen('{', r#"{"top":"TraceTop","#, 1),
            "duplicate key",
        ),
    ] {
        fs::write(&path, contents).unwrap();
        work.run(&args, Some(reason));
    }
    fs::write(&path, original).unwrap();
    let mut other = args.clone();
    let target = other.iter().position(|&s| s == "sv").unwrap();
    other[target] = "v";
    work.run(&other, Some("E_STALE_MAP"));
    fs::write(work.0.join("lane.xum"), format!("// shifted\n{LANE}")).unwrap();
    work.run(&args, Some("E_STALE_MAP"));
    fs::write(work.0.join("lane.xum"), LANE).unwrap();
    let original = fs::read(work.0.join("sv")).unwrap();
    fs::write(work.0.join("sv"), &original[..original.len() - 1]).unwrap();
    work.run(&args, Some("E_STALE_RTL"));
    fs::write(work.0.join("sv"), original).unwrap();
    let result: Value = serde_json::from_slice(&work.run(&args, None)).unwrap();
    assert_eq!(result["status"], "ambiguous");
}

#[test]
fn an_omitted_path_index_requires_an_explicit_instance() {
    // A shared two-way tree has seventeen definitions but 131,071 paths.
    // The map omits its convenience index at this size, not its call edges.
    let work = Work::new("index");
    let mut args = vec!["M16.xum".to_string()];
    for i in 0..=16 {
        let body = if i == 0 {
            "drive y=x".to_string()
        } else {
            let prev = i - 1;
            format!("inst a=M{prev}(x=x) inst b=M{prev}(x=x) drive y=a.y & b.y")
        };
        let name = format!("M{i}.xum");
        fs::write(
            work.0.join(&name),
            format!("module M{i}(in x:bit,out y:bit){{ {body} }}"),
        )
        .unwrap();
        if i < 16 {
            args.extend(["--lib".into(), name]);
        }
    }
    let args: Vec<_> = args.iter().map(String::as_str).collect();
    work.emit(&args, "map");
    work.emit(&args, "sv");
    let report = work.locate(&args, "sv", "map", &["--line", "1"]);
    assert_eq!(report["status"], "needs_instance");
    assert!(report["instances"].is_null());
    let path = format!("M16{}", ".a".repeat(16));
    let hit = work.locate(&args, "sv", "map", &["--line", "1", "--instance", &path]);
    assert_eq!(hit["status"], "unique");
    assert_eq!(hit["instances"], json!([path]));
    assert_eq!(hit["matches"][0]["source"]["file"], "M0.xum");
}

#[cfg(feature = "static-generate")]
#[test]
fn source_coordinates_and_internal_names_select_the_same_generated_path() {
    let work = Work::new("generated");
    fs::write(
        work.0.join("top.xum"),
        "module Top(in d:bit, out q:bit) {
            for i in 2 { inst u[i]=Branch(d=d) }
            drive q=u[0].q & u[1].q
        }",
    )
    .unwrap();
    fs::write(
        work.0.join("branch.xum"),
        "module Branch(in d:bit, out q:bit) {
            for r in 2 {
                for i in 2 { inst v[r][i]=Leaf(d=d) }
            }
            drive q=v[0][0].q | v[1][0].q | v[0][1].q | v[1][1].q
        }",
    )
    .unwrap();
    fs::write(
        work.0.join("lane.xum"),
        "module Leaf(in d:bit,out q:bit) { drive q=!d }",
    )
    .unwrap();
    let args = [SOURCE, &["--lib", "branch.xum"]].concat();
    work.emit(&args, "map");
    let text = work.emit(&args, "sv");
    for (module, source, actual) in [
        ("Branch", "Top.u[1]", "Top.u$gen$1"),
        ("Leaf", "Top.u[1].v[0][1]", "Top.u$gen$1.v$gen$0$1"),
    ] {
        let (line, _) = find(&text, &format!("module {module}("));
        let lookup =
            |path: &str| work.locate(&args, "sv", "map", &["--line", &line, "--instance", path]);
        let hit = lookup(source);
        assert_eq!(hit, lookup(actual));
        assert_eq!(hit["status"], "unique");
        assert_eq!(hit["instances"], json!([actual]));
        assert_eq!(hit["definition"], module);
    }
    for path in ["Top.u[2]", "Top.u[0].v[1]", "Top.u[01]"] {
        let cmd = [
            &["wave", "locate"][..],
            args.as_slice(),
            &[
                "--map",
                "map",
                "--target",
                "sv",
                "--rtl",
                "sv",
                "--line",
                "1",
                "--instance",
                path,
            ],
        ]
        .concat();
        work.run(&cmd, Some("E_INSTANCE"));
    }
}
