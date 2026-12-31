//! Explicit source roots select a library index by its full logical key.
//! Directory order must not change the graph, including after a failed edit.
use serde_json::Value;
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Command, Stdio};

const TOP: &str = r#"import common.logic as M
module Top(in d: bit, out y: bit) {
    inst u = M.Buffer(d = d)
    drive y = u.y
}"#;
const ENTRY: &str =
    r#"library Data { export Buffer from "Buffer.xum" private Raw from "Raw.xum" }"#;
const LEAF: &str = r#"library Built { export Cell from "Cell.xum" }"#;
const ROOTS: &[&str] = &["--library-root", "user libs", "--library-root", "generated"];
const REVERSE: &[&str] = &["--library-root", "generated", "--library-root", "user libs"];
const PINNED: &[&str] = &[
    "--library",
    "common.logic=user libs/common/logic.xum",
    "--library",
    "provider.cells.basic=generated/provider/cells/basic.xum",
];
const MISSING: &str = "user libs/provider/cells/basic.xum";
const SELECTED: &str = "generated/provider/cells/basic.xum";
const RAW: &str = "user libs/common/Raw.xum";

struct Fixture(PathBuf);

impl Fixture {
    fn new(label: &str) -> Self {
        let p =
            Self(std::env::temp_dir().join(format!("xumi roots {} {label}", std::process::id())));
        fs::create_dir(&p.0).unwrap();
        for (path, source) in [
            ("src/Top.xum", TOP),
            ("user libs/common/logic.xum", ENTRY),
            (
                "user libs/common/Buffer.xum",
                r#"module Buffer(in d: bit, out y: bit) {
                inst u = Raw(d = d)
                drive y = u.y
            }"#,
            ),
            (
                RAW,
                r#"import provider.cells.basic as C
module Raw(in d: bit, out y: bit) {
    inst u = C.Cell(d = d)
    drive y = u.y
}"#,
            ),
            (SELECTED, LEAF),
            (
                "generated/provider/cells/Cell.xum",
                "module Cell(in d: bit, out y: bit) { drive y = !d }",
            ),
            (
                "vectors.jsonl",
                r#"{"inputs":{"d":0},"expect":{"y":1}}
{"inputs":{"d":1},"expect":{"y":0}}"#,
            ),
            // No implicit current / importing directory or basename fallback.
            ("xumi.toml", "broken"),
            ("common/logic.xum", "broken"),
            ("src/common/logic.xum", "broken"),
            ("user libs/common/provider/cells/basic.xum", "broken"),
            ("user libs/provider/cells/basic/index.xum", "broken"),
            ("user libs/basic.xum", "broken"),
        ] {
            p.write(path, source);
        }
        p
    }

    fn write(&self, path: &str, data: &str) {
        let file = self.0.join(path);
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(file, data).unwrap();
    }

    fn cmd(&self, args: &[&str]) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.env_clear()
            .current_dir(&self.0)
            .arg("src/Top.xum")
            .args(args);
        cmd
    }

    fn emit(&self, args: &[&str], kind: &str) -> Vec<u8> {
        let out = self.cmd(args).args(["--emit", kind]).output().unwrap();
        assert!(out.status.success(), "{kind} {args:?} {out:?}");
        out.stdout
    }

    fn fails(&self, args: &[&str], contains: &[&str]) -> String {
        let out = self.cmd(args).output().unwrap();
        assert!(
            !out.status.success() && out.stdout.is_empty(),
            "{args:?} {out:?}"
        );
        let message = String::from_utf8(out.stderr).unwrap();
        for part in contains {
            assert!(message.contains(part), "{part:?} missing in {message}");
        }
        message
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn paths_for_nested_aliases_match_file_bindings_across_outputs() {
    let p = Fixture::new("nested");
    let report: Value = serde_json::from_slice(&p.emit(ROOTS, "sources")).unwrap();
    let exact: Value = serde_json::from_slice(&p.emit(PINNED, "sources")).unwrap();
    assert_eq!(report["bindings"], exact["bindings"]);
    assert_eq!(report["files"], exact["files"]);
    assert_eq!(report["files"].as_array().unwrap().len(), 6);
    assert_eq!(report["bindings"].as_array().unwrap().len(), 2);
    assert_eq!(p.emit(ROOTS, "sources"), p.emit(REVERSE, "sources"));
    for target in ["sv", "v", "rtlil", "gates", "map", "netmap"] {
        assert_eq!(p.emit(ROOTS, target), p.emit(PINNED, target), "{target}");
    }
    let absolute = p.0.join("generated");
    let out = p
        .cmd(&ROOTS[..2])
        .arg("--library-root")
        .arg(absolute)
        .args(["--sim", "vectors.jsonl"])
        .output()
        .unwrap();
    assert!(out.status.success(), "{out:?}");
    let rows: Vec<Value> = serde_json::Deserializer::from_slice(&out.stdout)
        .into_iter()
        .map(Result::unwrap)
        .collect();
    assert_eq!(rows[0]["after"]["y"], 1);
    assert_eq!(rows[1]["after"]["y"], 0);
    assert_eq!(rows[2]["checked"], 2);
    p.write("src/Top.xum", &TOP.replace("M.Buffer", "M.Raw"));
    p.fails(ROOTS, &["E_VISIBILITY", "Raw"]);
}

#[test]
fn missing_ambiguous_and_pinned_bindings_are_distinct() {
    let p = Fixture::new("choice");
    p.fails(&[], &["E_IMPORT", "src/Top.xum:1:8", "common.logic"]);
    let fallback = p.emit(ROOTS, "sv");
    fs::remove_file(p.0.join(SELECTED)).unwrap();
    let absent = [
        "E_IMPORT",
        "provider.cells.basic",
        "Raw.xum:1:8",
        MISSING,
        SELECTED,
    ];
    let a = p.fails(ROOTS, &absent);
    let b = p.fails(&[REVERSE, &["--emit", "sources"]].concat(), &absent);
    assert_eq!(a, b);
    p.write(SELECTED, LEAF);
    // Even byte-identical indices in different directories can have different members.
    p.write(MISSING, LEAF);
    p.write(
        "user libs/provider/cells/Cell.xum",
        "module Cell(in d: bit, out y: bit) { drive y = d }",
    );
    let conflict = [
        "E_LIBRARY",
        "provider.cells.basic",
        "Raw.xum:1:8",
        MISSING,
        SELECTED,
    ];
    let a = p.fails(ROOTS, &conflict);
    let b = p.fails(REVERSE, &conflict);
    assert_eq!(a, b);
    p.fails(&[ROOTS, &["--sim", "vectors.jsonl"]].concat(), &conflict);
    let pinned = [ROOTS, &PINNED[2..]].concat();
    assert_eq!(p.emit(&pinned, "sv"), fallback);
    fs::remove_file(p.0.join(SELECTED)).unwrap();
    p.fails(&pinned, &["E_IO", SELECTED]);
}

#[test]
fn roots_are_explicit_lexical_paths_and_errors_do_not_trigger_fallback() {
    let p = Fixture::new("names");
    for invalid in ["", "-", "dir\nname"] {
        p.fails(&["--library-root", invalid], &["E_LIBRARY"]);
    }
    let repeated = [ROOTS, &["--library-root", "./generated/"]].concat();
    let expected = p.emit(ROOTS, "sv");
    assert_eq!(p.emit(&repeated, "sv"), expected);
    // A directory masquerading as an index is not an absent candidate.
    fs::create_dir(p.0.join(MISSING)).unwrap();
    p.fails(ROOTS, &[MISSING, "Raw.xum:1:8"]);
    // A pinned key requires no candidate probes.
    assert_eq!(p.emit(&[ROOTS, &PINNED[2..]].concat(), "sv"), expected);
}

#[test]
fn outputs_cannot_replace_inputs_or_create_a_second_candidate() {
    let p = Fixture::new("output");
    for target in ["sources", "sv"] {
        for path in [SELECTED, RAW, MISSING] {
            let before = fs::read(p.0.join(path)).ok();
            let why = if path == MISSING {
                "candidate"
            } else {
                "overwrite"
            };
            p.fails(&[ROOTS, &["--emit", target, "-o", path]].concat(), &[why]);
            assert_eq!(fs::read(p.0.join(path)).ok(), before);
        }
    }
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink("user libs/provider/cells", p.0.join("link")).unwrap();
        p.fails(&[ROOTS, &["-o", "link/basic.xum"]].concat(), &["candidate"]);
        assert!(!p.0.join(MISSING).exists());
    }
    let out = p
        .cmd(ROOTS)
        .args(["-o", "generated/design.sv"])
        .output()
        .unwrap();
    assert!(out.status.success(), "{out:?}");
    assert_eq!(
        fs::read(p.0.join("generated/design.sv")).unwrap(),
        p.emit(ROOTS, "sv")
    );
}

#[test]
fn session_detects_new_candidates_and_recovers_with_the_cold_result() {
    let p = Fixture::new("edit");
    let mut child = p
        .cmd(ROOTS)
        .arg("--session")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut writer = child.stdin.take().unwrap();
    let mut replies = BufReader::new(child.stdout.take().unwrap()).lines();
    let mut request = || -> Value {
        writeln!(writer, r#"{{"emit":"sv"}}"#).unwrap();
        serde_json::from_str(&replies.next().unwrap().unwrap()).unwrap()
    };
    let first = request();
    assert_eq!(first["ok"], true, "{first}");
    p.write(MISSING, LEAF);
    let conflict = request();
    assert_eq!(conflict["ok"], false, "{conflict}");
    assert!(conflict["error"].as_str().unwrap().contains("E_LIBRARY"));
    fs::remove_file(p.0.join(MISSING)).unwrap();
    let restored = request();
    assert_eq!(restored["sv"], first["sv"]);
    drop(writer);
    assert!(!child.wait().unwrap().success());
    assert_eq!(
        restored["sv"].as_str().unwrap().as_bytes(),
        p.emit(ROOTS, "sv")
    );
}

#[cfg(unix)]
#[test]
fn a_dangling_output_cannot_create_a_candidate() {
    let p = Fixture::new("dangling-out");
    std::os::unix::fs::symlink(MISSING, p.0.join("out.sv")).unwrap();
    p.fails(&[ROOTS, &["-o", "out.sv"]].concat(), &["out.sv"]);
    assert!(!p.0.join(MISSING).exists());
}

#[cfg(unix)]
#[test]
fn a_dangling_candidate_cannot_become_an_output_alias() {
    let p = Fixture::new("dangling-candidate");
    let out = p.0.join("out.sv");
    std::os::unix::fs::symlink(&out, p.0.join(MISSING)).unwrap();
    p.fails(&[ROOTS, &["-o", "out.sv"]].concat(), &["E_IO", MISSING]);
    assert!(!out.exists());
}

// An absent candidate is part of the selected source graph too. Creating a file
// where its directory would go changes a second identical build into E_IO.
impl Fixture {
    fn blocked(&self, roots: &[&str], dest: &str, candidate: &str) {
        for kind in ["v", "source-graph"] {
            let args = [roots, &["--emit", kind, "-o", dest]].concat();
            let clean = self.emit(roots, kind);
            for _ in 0..2 {
                self.fails(&args, &[dest, "candidate", candidate]);
                assert!(!self.0.join(dest).try_exists().unwrap());
            }
            assert_eq!(self.emit(roots, kind), clean);
        }
    }

    fn repeatable(&self, roots: &[&str], dest: &str) {
        let expected = self.emit(roots, "v");
        for _ in 0..2 {
            let output = self
                .cmd(roots)
                .args(["--emit", "v", "-o", dest])
                .output()
                .unwrap();
            assert!(output.status.success(), "{dest}: {output:?}");
            assert_eq!(fs::read(self.0.join(dest)).unwrap(), expected);
        }
    }
}

#[test]
fn protect_missing_root_and_every_probed_library_directory() {
    let p = Fixture::new("missing-directory");
    let roots = [ROOTS, &["--library-root", "obj"]].concat();
    p.blocked(&roots, "obj", "obj/common/logic.xum");
    fs::create_dir(p.0.join("obj")).unwrap();
    p.blocked(&roots, "obj/common", "obj/common/logic.xum");
    p.blocked(&roots, "obj/provider", "obj/provider/cells/basic.xum");
    fs::create_dir(p.0.join("obj/provider")).unwrap();
    p.blocked(&roots, "obj/provider/cells", "obj/provider/cells/basic.xum");

    p.repeatable(&roots, "obj/common.out");
    p.repeatable(&roots, "obj/provider/cells2");
    // An exact binding bypasses this key's probes without disabling transitive ones.
    let exact = [&roots[..], &PINNED[..2]].concat();
    p.repeatable(&exact, "obj/common");
    p.blocked(&exact, "obj/provider/cells", "obj/provider/cells/basic.xum");
}

#[cfg(unix)]
#[test]
fn protect_physical_directory_aliases_without_lexical_false_positives() {
    use std::os::unix::fs::symlink;
    let p = Fixture::new("missing-directory-alias");
    let roots = [ROOTS, &["--library-root", "obj"]].concat();
    fs::create_dir(p.0.join("obj")).unwrap();
    symlink("obj", p.0.join("alias")).unwrap();
    p.blocked(&roots, "alias/common", "obj/common/logic.xum");

    fs::create_dir_all(p.0.join("obj/sub")).unwrap();
    symlink("obj/sub", p.0.join("via")).unwrap();
    p.blocked(&roots, "via/../common", "obj/common/logic.xum");
    fs::create_dir_all(p.0.join("safe/sub")).unwrap();
    symlink("../safe/sub", p.0.join("obj/via")).unwrap();
    p.repeatable(&roots, "obj/via/../common");
    assert!(p.0.join("safe/common").is_file());
    assert!(!p.0.join("obj/common").exists());
}

#[cfg(unix)]
#[test]
fn protect_missing_targets_of_intermediate_directory_symlinks() {
    use std::os::unix::fs::symlink;
    let p = Fixture::new("missing-directory-target");
    let roots = [ROOTS, &["--library-root", "obj"]].concat();
    fs::create_dir(p.0.join("obj")).unwrap();
    symlink("../redirect/path", p.0.join("obj/common")).unwrap();
    symlink(p.0.join("absent/parent"), p.0.join("redirect")).unwrap();
    p.blocked(&roots, "absent", "obj/common/logic.xum");
    fs::create_dir(p.0.join("absent")).unwrap();
    p.blocked(&roots, "absent/parent", "obj/common/logic.xum");
    p.repeatable(&roots, "absent/parent.out");
}
