//! An import occurrence and the library index it reaches have different identities.
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

struct Fixture(PathBuf);

impl Fixture {
    fn new(label: &str, files: &[(&str, &str)]) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi-graph-{}-{label}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let p = Self(dir);
        for (name, source) in files {
            let file = p.0.join(name);
            fs::create_dir_all(file.parent().unwrap()).unwrap();
            fs::write(file, source).unwrap();
        }
        p
    }

    fn command(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0).env_clear();
        cmd
    }

    fn graph(&self, libs: &[&str], owners: &[(&str, &str)]) -> Value {
        let request = json!({
            "version":1, "top":"Top.xum", "libs":libs, "library_roots":["lib"],
            "emit":["sources","source-graph"]
        });
        let mut child = self
            .command()
            .arg("--session-v1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        writeln!(child.stdin.take().unwrap(), "{request}").unwrap();
        let out = child.wait_with_output().unwrap();
        let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert!(out.status.success() && reply["ok"] == true, "{reply}");

        for target in ["sources", "source-graph"] {
            let mut cmd = self.command();
            cmd.args(["Top.xum", "--library-root", "lib", "--emit", target]);
            for path in libs {
                cmd.args(["--lib", path]);
            }
            let out = cmd.output().unwrap();
            assert!(out.status.success(), "{out:?}");
            let cli: Value = serde_json::from_slice(&out.stdout).unwrap();
            assert_eq!(cli, reply["artifacts"][target]);
        }
        let legacy = &reply["artifacts"]["sources"];
        let graph = &reply["artifacts"]["source-graph"];
        assert_eq!(legacy["format"], "xumi-sources-v1");
        assert!(legacy.get("relative_bindings").is_none());
        assert_eq!(graph["format"], "xumi-source-graph-v1");
        assert!(graph["bindings"].is_array() && graph["relative_bindings"].is_array());
        if graph["bindings"] == json!([]) {
            assert!(legacy.get("bindings").is_none());
        } else {
            assert_eq!(legacy["bindings"], graph["bindings"]);
        }
        let mut files = legacy["files"].clone();
        let rows = files.as_array_mut().unwrap();
        for row in rows.iter() {
            for field in ["path", "kind", "name", "library", "public", "sha256"] {
                assert!(row.get(field).is_some(), "{field} missing in {row}");
            }
            assert!(row.get("owner").is_none());
        }
        for &(path, index) in owners {
            let row = rows.iter_mut().find(|row| row["path"] == path).unwrap();
            assert_eq!(row["kind"], "module");
            row["owner"] = json!(index);
        }
        assert_eq!(graph["files"], files);
        graph.clone()
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn standalone_modules_have_two_empty_edge_lists() {
    let p = Fixture::new(
        "standalone",
        &[("Top.xum", "module Top(in d:bit,out y:bit) { drive y=d }")],
    );
    let graph = p.graph(&[], &[]);
    assert_eq!(graph["files"].as_array().unwrap().len(), 1);
    assert_eq!(graph["bindings"], json!([]));
    assert_eq!(graph["relative_bindings"], json!([]));
}

const LEFT: &str = "lib/math/left.xum";
const RIGHT: &str = "lib/math/right.xum";
const CELL: &str = "module Cell(in d:bit,out y:bit) { drive y=d }";

#[test]
fn a_relative_import_owns_members_without_a_logical_key() {
    let p = Fixture::new(
        "relative",
        &[
            (
                "Top.xum",
                r#"import Math from "lib/./math/left.xum"
module Top(in d:bit,out y:bit) { inst u=Math.Cell(d=d) drive y=u.y }"#,
            ),
            (LEFT, r#"library Math { export Cell from "Cell.xum" }"#),
            ("lib/math/Cell.xum", CELL),
        ],
    );
    let graph = p.graph(&[], &[("lib/math/Cell.xum", LEFT)]);
    assert_eq!(graph["bindings"], json!([]));
    assert_eq!(
        graph["relative_bindings"],
        json!([{
            "source":"Top.xum", "local":"Math", "path":LEFT,
            "library":"Math", "line":1, "column":18
        }])
    );
    let files = graph["files"].as_array().unwrap();
    assert_eq!(files.len(), 3);
    assert!(files.iter().all(|row| row.get("key").is_none()));
}

#[test]
fn a_logical_import_does_not_create_a_relative_edge() {
    let p = Fixture::new(
        "logical",
        &[
            (
                "Top.xum",
                r#"import math.left
module Top(in d:bit,out y:bit) { inst u=left.Cell(d=d) drive y=u.y }"#,
            ),
            (LEFT, r#"library Math { export Cell from "Cell.xum" }"#),
            ("lib/math/Cell.xum", CELL),
        ],
    );
    let graph = p.graph(&[], &[("lib/math/Cell.xum", LEFT)]);
    assert_eq!(graph["relative_bindings"], json!([]));
    assert_eq!(
        graph["bindings"],
        json!([{
            "source":"Top.xum", "local":"left", "path":LEFT, "key":"math.left",
            "library":"Math", "line":1, "column":8
        }])
    );
    for row in graph["files"].as_array().unwrap() {
        if row["library"] == "Math" {
            assert_eq!(row["key"], "math.left");
        } else {
            assert_eq!(row["path"], "Top.xum");
            assert!(row.get("key").is_none());
        }
    }
}

#[test]
fn an_index_with_a_logical_key_keeps_its_relative_import_site() {
    let p = Fixture::new(
        "mixed",
        &[
            (
                "Top.xum",
                r#"import math.left as A
import math.right as B
module Top(in d:bit,out y:bit) {
    inst h=Helper(d=d)
    inst a=A.Cell(d=h.y)
    inst b=B.Cell(d=a.y)
    drive y=b.y
}"#,
            ),
            (
                "src/Helper.xum",
                r#"// Same left index through a relative import.
import Math from "../lib/math/left.xum"
module Helper(in d:bit,out y:bit) { inst h=Math.Cell(d=d) drive y=h.y }"#,
            ),
            (
                LEFT,
                r#"library Math { export Cell from "a.xum" private Raw from "impl/raw.xum" }"#,
            ),
            (RIGHT, r#"library Math { export Cell from "b.xum" }"#),
            (
                "lib/math/a.xum",
                "module Cell(in d:bit,out y:bit) { inst r=Raw(d=d) drive y=r.y }",
            ),
            ("lib/math/b.xum", CELL),
            (
                "lib/math/impl/raw.xum",
                "module Raw(in d:bit,out y:bit) { drive y=!d }",
            ),
        ],
    );
    let graph = p.graph(
        &["src/Helper.xum"],
        &[
            ("lib/math/a.xum", LEFT),
            ("lib/math/b.xum", RIGHT),
            ("lib/math/impl/raw.xum", LEFT),
        ],
    );
    assert_eq!(graph["files"].as_array().unwrap().len(), 7);
    assert_eq!(
        graph["bindings"],
        json!([
            {"source":"Top.xum","local":"A","path":LEFT,"library":"Math","line":1,"column":8,"key":"math.left"},
            {"source":"Top.xum","local":"B","path":RIGHT,"library":"Math","line":2,"column":8,"key":"math.right"}
        ])
    );
    assert_eq!(
        graph["relative_bindings"],
        json!([{
            "source":"src/Helper.xum", "local":"Math", "path":LEFT,
            "library":"Math", "line":2, "column":18
        }])
    );
}
