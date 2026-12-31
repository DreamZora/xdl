//! Extension boundaries apply to every import, including unused and relative edges.
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

const ROOT: &[&str] = &["--extension", "first"];
const BOTH: &[&str] = &["--extension", "first", "--extension", "second/helper"];
const FIRST: &str = r#"schema=1
name="front"
version="1.0.0"
[files]
index="Ops.xum"
body="Pass.xum"
[libraries]
ops="index"
"#;
const DEPENDENCY: &str = "[dependencies]\nhelper=\"../second/helper\"\n";
const SECOND: &str = r#"schema=1
name="helper"
version="1.0.0"
[files]
index="math.xum"
body="Flip.xum"
[libraries]
math="index"
"#;
const VIA_FRONT: &str = "import front.ops as L";
const VIA_HELPER: &str = "import helper.math as M";
const VIA_PATH: &str = r#"import Math from "../second/helper/math.xum""#;

struct Fixture(PathBuf);

impl Fixture {
    fn new(label: &str) -> Self {
        let dir =
            std::env::temp_dir().join(format!("xumi extension {} {label}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let p = Self(dir);
        p.write("first/package.toml", &format!("{FIRST}{DEPENDENCY}"));
        p.write(
            "first/Ops.xum",
            r#"library Ops { export Pass from "Pass.xum" }"#,
        );
        p.pass(VIA_HELPER, "M");
        p.write("second/helper/package.toml", SECOND);
        p.write(
            "second/helper/math.xum",
            r#"library Math { export Flip from "Flip.xum" }"#,
        );
        p.write(
            "second/helper/Flip.xum",
            "module Flip(in d:bit, out y:bit) { drive y=!d }",
        );
        p.write("stim.jsonl", r#"{"inputs":{"d":1},"expect":{"y":0}}"#);
        p.write(
            "Top.xum",
            &format!(
                "{VIA_FRONT}\nmodule Top(in d:bit, out y:bit) {{
            inst i=L.Pass(d=d)
            drive y=i.y
        }}"
            ),
        );
        p
    }

    fn pass(&self, import: &str, alias: &str) {
        self.write(
            "first/Pass.xum",
            &format!(
                "{import}\nmodule Pass(in d:bit, out y:bit) {{
            inst i={alias}.Flip(d=d)
            drive y=i.y
        }}"
            ),
        );
    }

    fn write(&self, path: &str, contents: &str) {
        let path = self.0.join(path);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, contents).unwrap();
    }

    fn command(&self, top: &str, args: &[&str]) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0).env_clear().arg(top).args(args);
        cmd
    }

    fn graph(&self, args: &[&str]) -> Value {
        let out = self
            .command("Top.xum", args)
            .args(["--emit", "source-graph"])
            .output()
            .unwrap();
        assert!(out.status.success(), "{out:?}");
        serde_json::from_slice(&out.stdout).unwrap()
    }

    fn denied(&self, mut cmd: Command, location: &str) {
        let out = cmd.output().unwrap();
        assert!(!out.status.success() && out.stdout.is_empty(), "{out:?}");
        let msg = String::from_utf8(out.stderr).unwrap();
        assert!(
            msg.contains("E_EXTENSION") && msg.contains(location),
            "{msg}"
        );
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn a_private_dependency_is_usable_only_by_its_direct_consumer() {
    let p = Fixture::new("private");
    let before = p.graph(ROOT);
    assert_eq!(before["bindings"].as_array().unwrap().len(), 2);
    let sim = p
        .command("Top.xum", ROOT)
        .args(["--sim", "stim.jsonl"])
        .output()
        .unwrap();
    assert!(sim.status.success(), "{sim:?}");
    for import in [VIA_HELPER, r#"import Math from "second/helper/math.xum""#] {
        // The unused edge alone must suffice, even if no member is instantiated.
        p.write(
            "Top.xum",
            &format!("{import}\nmodule Top(in d:bit, out y:bit) {{ drive y=!d }}"),
        );
        for mode in [
            ["--emit", "source-graph"],
            ["--emit", "v"],
            ["--sim", "stim.jsonl"],
        ] {
            let mut cmd = p.command("Top.xum", ROOT);
            cmd.args(mode);
            p.denied(cmd, "Top.xum:1:");
        }
        p.graph(BOTH);
    }
}

#[test]
fn sibling_extensions_and_source_roots_do_not_grant_package_permissions() {
    let p = Fixture::new("sibling");
    let before = p.graph(BOTH);
    p.write("first/package.toml", FIRST);
    for opts in [BOTH, &["--extension", "first", "--library-root", "second"]] {
        p.denied(p.command("Top.xum", opts), "Pass.xum:1:8");
    }
    p.pass(VIA_PATH, "Math");
    for opts in [BOTH, ROOT] {
        p.denied(p.command("Top.xum", opts), "Pass.xum:1:");
    }
    p.write("first/package.toml", &format!("{FIRST}{DEPENDENCY}"));
    assert_eq!(
        p.graph(ROOT)["relative_bindings"].as_array().unwrap().len(),
        1
    );
    p.write(
        "second/helper/package.toml",
        SECOND.split("[libraries]").next().unwrap(),
    );
    p.denied(p.command("Top.xum", ROOT), "Pass.xum:1:");
    p.write("second/helper/package.toml", SECOND);
    p.pass(VIA_HELPER, "M");
    assert_eq!(
        p.graph(&["--extension", "second/helper", "--extension", "first"]),
        before
    );
}

#[test]
fn dependencies_cannot_be_borrowed_through_an_intermediate_package() {
    let p = Fixture::new("indirect");
    p.write(
        "middle/package.toml",
        &format!("schema=1\nname=\"mid\"\nversion=\"1.0.0\"\n{DEPENDENCY}"),
    );
    p.write(
        "first/package.toml",
        &format!("{FIRST}[dependencies]\nmid=\"../middle\"\n"),
    );
    p.denied(p.command("Top.xum", ROOT), "Pass.xum:1:8");
    p.pass(VIA_PATH, "Math");
    p.denied(p.command("Top.xum", ROOT), "Pass.xum:1:");
    p.write(
        "first/package.toml",
        &format!("{FIRST}{DEPENDENCY}mid=\"../middle\"\n"),
    );
    p.graph(ROOT);
}

#[test]
fn index_members_must_be_registered_in_the_same_package() {
    let p = Fixture::new("members");
    for (path, text) in [
        (
            "first/Ops.xum",
            r#"library Ops { export Pass from "Pass.xum" private Spare from "Spare.xum" }"#,
        ),
        (
            "first/Spare.xum",
            "module Spare(in d:bit, out y:bit) { drive y=d }",
        ),
    ] {
        p.write(path, text);
    }
    p.denied(p.command("Top.xum", ROOT), "Spare.xum");
    p.write(
        "first/package.toml",
        &format!("{FIRST}{DEPENDENCY}").replace("[files]", "[files]\nspare=\"Spare.xum\""),
    );
    p.graph(ROOT);
    p.write(
        "second/helper/math.xum",
        r#"library Math { export Flip from "../../first/Flip.xum" }"#,
    );
    p.write(
        "second/helper/package.toml",
        &SECOND.replace("body=\"Flip.xum\"", ""),
    );
    p.write(
        "first/package.toml",
        &format!("{FIRST}{DEPENDENCY}")
            .replace("[files]", "[files]\nspare=\"Spare.xum\"\nleaf=\"Flip.xum\""),
    );
    fs::rename(
        p.0.join("second/helper/Flip.xum"),
        p.0.join("first/Flip.xum"),
    )
    .unwrap();
    p.denied(p.command("Top.xum", ROOT), "Flip.xum");
}

#[test]
fn relative_indices_local_to_a_package_do_not_need_public_exports() {
    let p = Fixture::new("same");
    p.pass(r#"import Math from "math.xum""#, "Math");
    for name in ["math.xum", "Flip.xum"] {
        fs::rename(
            p.0.join("second/helper").join(name),
            p.0.join("first").join(name),
        )
        .unwrap();
    }
    p.write("first/package.toml", FIRST);
    p.denied(p.command("Top.xum", ROOT), "math.xum");
    p.write(
        "first/package.toml",
        &FIRST.replace(
            "[files]",
            "[files]\ninternal=\"math.xum\"\nleaf=\"Flip.xum\"",
        ),
    );
    p.graph(ROOT);
    p.write(
        "Top.xum",
        r#"import Math from "first/math.xum"
module Top(in d:bit, out y:bit) { drive y=d }"#,
    );
    p.denied(p.command("Top.xum", ROOT), "Top.xum:1:");
}

#[cfg(unix)]
#[test]
fn aliases_cannot_disguise_the_private_index_as_an_ordinary_library() {
    let p = Fixture::new("aliases");
    p.write(
        "Top.xum",
        r#"import Math from "shadow/math.xum"
module Top(in d:bit, out y:bit) { drive y=d }"#,
    );
    let shadow = p.0.join("shadow");
    std::os::unix::fs::symlink("second/helper", &shadow).unwrap();
    p.denied(p.command("Top.xum", ROOT), "Top.xum:1:");
    fs::remove_file(&shadow).unwrap();
    fs::create_dir(&shadow).unwrap();
    for name in ["math.xum", "Flip.xum"] {
        fs::hard_link(p.0.join("second/helper").join(name), shadow.join(name)).unwrap();
    }
    p.denied(p.command("Top.xum", ROOT), "shadow/");
}

#[test]
fn passing_registered_inputs_as_standalone_sources_is_rejected() {
    let p = Fixture::new("standalone");
    let member = "second/helper/Flip.xum";
    let index = "second/helper/math.xum";
    p.denied(p.command(member, ROOT), member);
    let mut cmd = p.command(member, ROOT);
    cmd.args(["--lib", index]);
    p.denied(cmd, "second/helper/");
    p.write("Top.xum", "module Top(in d:bit, out y:bit) { drive y=d }");
    let mut cmd = p.command("Top.xum", ROOT);
    cmd.args(["--lib", index]);
    p.denied(cmd, index);
}
