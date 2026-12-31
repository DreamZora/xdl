//! Query source headers and elaborate exports without invoking xumi_tools.
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

fn run(cwd: &Path, args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(cwd)
        .args(args)
        .output()
        .unwrap()
}

fn query(cwd: &Path, args: &[&str]) -> Value {
    let out = run(cwd, &[&["catalog"][..], args, &["--json"]].concat());
    assert!(out.status.success(), "{args:?} {out:?}");
    serde_json::from_slice(&out.stdout).unwrap()
}

#[cfg(feature = "native")]
#[test]
fn show_distinguishes_equal_width_shapes_from_the_same_library() {
    let cwd = Path::new(".");
    for (rows, cols) in [(2, 3), (3, 2)] {
        let args = [
            "show",
            "demo.samples.readout",
            "--library",
            "demo.samples=examples/sampling/samples.xum",
            "-P",
            &format!("ROWS={rows}"),
            "-P",
            &format!("COLS={cols}"),
        ];
        let pin = &query(cwd, &args)["signature"]["inputs"]["request_words"];
        assert_eq!(pin["type"], "uint[24]");
        assert_eq!(pin["layout"]["shape"], json!([rows, cols]));
        let output = run(cwd, &[&["catalog"][..], &args].concat());
        assert!(output.status.success());
        let text = String::from_utf8(output.stdout).unwrap();
        assert!(text.contains(&format!("request.words: Grid[{rows},{cols}]: sint[4]")));
        assert!(text.contains("request.cursor: Cursor"));
    }
}

fn reject(cwd: &Path, args: &[&str], code: &str) -> String {
    let out = run(cwd, &[&["catalog"][..], args].concat());
    assert_eq!(out.status.code(), Some(1), "{args:?}: {out:?}");
    assert!(out.stdout.is_empty(), "{args:?}");
    let error: Value = serde_json::from_slice(&out.stderr).unwrap();
    assert_eq!(error["status"], "failed");
    assert_eq!(error["code"], code, "{error}");
    error["message"].as_str().unwrap().to_owned()
}

struct TestDir(PathBuf);

impl TestDir {
    fn new(name: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xumi-catalog-{name}-{}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
    fn write(&self, leaf: &str, text: &str) {
        fs::write(self.0.join(leaf), text).unwrap();
    }
}

impl Drop for TestDir {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn explicit_maps_preserve_library_scope_and_load_only_the_selected_closure() {
    let dir = TestDir::new("library");
    let cwd = &dir.0;
    dir.write(
        "mapping.toml",
        r#"[libraries]
"local.module" = "top '文件'.xum"
"other.module" = "other.xum"
"unrelated.key" = "missing.xum"
"#,
    );
    dir.write(
        "top '文件'.xum",
        r#"library blocks {
        export cell from "root.xum"
        private helper from "helper.xum"
    }"#,
    );
    dir.write(
        "other.xum",
        r#"library blocks { export cell from "other_cell.xum" }"#,
    );
    dir.write(
        "root.xum",
        "import other.module as b
        module cell[W:pos=4](in d:uint[W],out q:uint[W]) where W<=8 {
            inst h=helper[W=W](d=d)
            inst peer=b.cell[W=W](d=h.q)
            drive q=peer.q
        }",
    );
    dir.write(
        "helper.xum",
        "module helper[W:pos=4](in d:uint[W],out q:uint[W]) {drive q=d}",
    );
    dir.write(
        "other_cell.xum",
        "module cell[W:pos=7](in d:uint[W],out q:uint[W]) {drive q=d +% 1}",
    );
    let keys = ["--catalog", "mapping.toml", "local.module"];
    let list = query(cwd, &[&["list"][..], &keys].concat());
    assert_eq!(list.as_object().unwrap().len(), 1);
    let exports = &list["local.module"]["exports"];
    assert_eq!(exports.as_object().unwrap().len(), 1);
    let checked = query(cwd, &[&["check"][..], &keys].concat());
    assert_eq!(checked["sources"], 5);
    assert_eq!(
        checked["checked"],
        json!({"local.module.cell":exports["cell"]["sha256"]})
    );
    let show = [
        "show",
        "local.module.cell",
        "--catalog",
        "mapping.toml",
        "-P",
        "W=5",
    ];
    let cell = query(cwd, &show);
    assert_eq!(cell["signature"]["module"], "local$module$$cell");
    assert_eq!(cell["signature"]["outputs"]["q"]["width"], 5);
    assert_eq!(cell["signature"]["source"], exports["cell"]["source"]);
    reject(
        cwd,
        &["show", "local.module.helper", "--catalog", "mapping.toml"],
        "E_VISIBILITY",
    );
    let err = reject(cwd, &[&show[..5], &["W=9"]].concat(), "E_SIGNATURE");
    assert!(
        err.contains("E_CONSTRAINT") && err.contains("root.xum:"),
        "{err}"
    );
    let select = ["select", "--catalog", "mapping.toml", "local.module"];
    let flags = query(cwd, &select);
    assert_eq!(
        flags,
        json!([
            "--library",
            "local.module=top '文件'.xum",
            "--library",
            "other.module=other.xum"
        ])
    );
    dir.write(
        "app.xum",
        "import local.module as a
        module app(in x:uint[4], out y:uint[4]) {inst u=a.cell(d=x) drive y=u.q}",
    );
    dir.write(
        "input.jsonl",
        "{\"inputs\":{\"x\":15},\"expect\":{\"y\":0}}\n",
    );
    let mut args = vec!["app.xum", "--sim", "input.jsonl"];
    args.extend(
        flags
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap()),
    );
    assert!(run(cwd, &args).status.success());
    let out = run(
        cwd,
        &[
            "catalog",
            "select",
            "--catalog",
            "mapping.toml",
            "local.module",
            "--toml",
            ".",
        ],
    );
    assert!(out.status.success());
    dir.write("selected.toml", &String::from_utf8(out.stdout).unwrap());
    assert_eq!(
        query(
            cwd,
            &[
                "show",
                "local.module.cell",
                "--catalog",
                "selected.toml",
                "-P",
                "W=5"
            ]
        ),
        cell
    );
    dir.write("root.xum", "module cell(???");
    assert!(
        query(cwd, &[&["list"][..], &keys].concat())["local.module"]["exports"]["cell"].is_object()
    );
    assert!(reject(cwd, &[&["check"][..], &keys].concat(), "E_SIGNATURE").contains("E_SYNTAX"));
    fs::remove_file(cwd.join("helper.xum")).unwrap();
    reject(cwd, &[&["list"][..], &keys].concat(), "E_IO");
}

#[test]
fn an_explicit_rom_image_is_used_to_check_the_public_module() {
    let dir = TestDir::new("image");
    dir.write("table.xum", r#"library table {export Rom from "rom.xum"}"#);
    dir.write("rom.xum", include_str!("../examples/storage/rom.xum"));
    dir.write("rom.hex", include_str!("../examples/storage/rom.hex"));
    let args = [
        "show",
        "vendor.table.Rom",
        "--library",
        "vendor.table=table.xum",
    ];
    assert!(reject(&dir.0, &args, "E_SIGNATURE").contains("E_IMAGE"));
    let data = query(&dir.0, &[&args[..], &["--image", "CODE=rom.hex"]].concat());
    assert_eq!(data["signature"]["outputs"]["q"]["type"], "uint[8]");
}

#[test]
fn malformed_keys_and_accidental_implicit_bindings_do_not_open_files() {
    let dir = TestDir::new("missing");
    let cwd = &dir.0;
    dir.write("bad.toml", "[libraries]\nfoo.bar='missing.xum'");
    reject(cwd, &["list", "--catalog", "bad.toml"], "E_LIBRARY");
    dir.write("bad.toml", "[libraries]\nx='/absolute.xum'");
    reject(cwd, &["list", "--catalog", "bad.toml"], "E_LIBRARY");
    dir.write("bad.toml", "[other]\nx='missing.xum'");
    reject(cwd, &["list", "--catalog", "bad.toml"], "E_CATALOG");
    reject(cwd, &["list", "--library-root", "."], "E_CATALOG");
    reject(cwd, &["list", "--std"], "E_CATALOG");
    reject(cwd, &["list", "--library", "a..b=unknown.xum"], "E_LIBRARY");
    reject(
        cwd,
        &[
            "list",
            "--library",
            "x=lib.xum",
            "--library",
            "x=second.xum",
        ],
        "E_LIBRARY",
    );
    reject(
        cwd,
        &["check", "--library-root", ".", "a", "a"],
        "E_LIBRARY",
    );
    reject(
        cwd,
        &["list", "--library-root", ".", "a\nimport b"],
        "E_LIBRARY",
    );
    dir.write("catalog", "module normal(in x: bit,out y:bit) {drive y=x}");
    let plain = run(cwd, &["catalog", "--emit", "signature"]);
    assert!(plain.status.success());
    assert_eq!(
        serde_json::from_slice::<Value>(&plain.stdout).unwrap()["module"],
        "normal"
    );
}

#[test]
fn old_explicit_map_and_shipped_catalog_agree() {
    let cwd = Path::new(".");
    let shipped = query(cwd, &["list", "--std", "--library-root", "stdlib"]);
    let old = query(cwd, &["list", "--catalog", "xumi_tools/catalog/std.toml"]);
    assert_eq!(shipped, old);
    let roots = query(cwd, &["select", "--library-root", "stdlib", "std.bits"]);
    assert_eq!(roots, json!(["--library", "std.bits=stdlib/std/bits.xum"]));
    reject(
        cwd,
        &[
            "show",
            "std.memory.forward_mask",
            "--catalog",
            "stdlib/catalog.toml",
        ],
        "E_VISIBILITY",
    );
}

#[cfg(feature = "native")]
#[test]
fn check_covers_public_signatures_and_warns_without_blocking_specialization() {
    let cwd = Path::new(".");
    let checked = query(cwd, &["check", "--catalog", "stdlib/catalog.toml"]);
    assert_eq!(checked["status"], "ok");
    assert_eq!(checked["checked"].as_object().unwrap().len(), 40);
    assert_eq!(checked["sources"], 55);
    assert_eq!(checked["keys"].as_array().unwrap().len(), 7);
    let samples = checked["samples"].as_object().unwrap();
    assert_eq!(samples.len(), 16);
    for op in [
        "slot",
        "fifo",
        "pipeline",
        "merge",
        "broadcast",
        "gather",
        "scatter",
        "crossing",
        "arbitrate",
        "group_arbiter",
        "cut",
        "join_many",
        "ram_fifo",
        "reorder",
        "repack",
        "route",
    ] {
        assert_eq!(samples[&format!("std.stream.{op}")], json!({"T":"uint[8]"}));
    }
    let out = run(
        cwd,
        &[
            "catalog",
            "show",
            "std.flow.stored",
            "--library-root",
            "stdlib",
            "-P",
            "W=17",
            "--json",
        ],
    );
    assert!(out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("N_UNVERIFIED_PARAMS"));
    let data: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(data["signature"]["inputs"]["data_in"]["width"], 17);
}

#[cfg(feature = "native")]
#[test]
fn sample_is_visible_in_catalog_only_and_never_replaces_an_explicit_binding() {
    let cwd = Path::new(".");
    let args = ["show", "std.stream.fifo", "--library-root", "stdlib"];
    assert!(reject(cwd, &args, "E_SIGNATURE").contains("requires T"));
    let mapped = [&args[..], &["--std"]].concat();
    let sample = query(cwd, &mapped);
    assert_eq!(sample["sample"], json!({"T":"uint[8]"}));
    assert_eq!(
        sample["signature"]["outputs"]["dst_data"]["type"],
        "uint[8]"
    );
    let signed = query(
        cwd,
        &[&mapped[..], &["--type", "T=sint[17]", "-P", "D=5"]].concat(),
    );
    assert!(signed.get("sample").is_none());
    let signature = &signed["signature"];
    assert_eq!(signature["type_parameters"]["T"]["type"], "sint[17]");
    assert_eq!(signature["inputs"]["src_data"]["type"], "sint[17]");
    assert_eq!(signature["outputs"]["dst_data"]["type"], "sint[17]");
    assert_eq!(signature["outputs"]["used"]["width"], 3);
    for bad in ["T=uint[0]", "T=uint[1048577]", "T=clock", "Other=bit"] {
        reject(
            cwd,
            &[&mapped[..], &["--type", bad]].concat(),
            "E_SIGNATURE",
        );
    }
    reject(
        cwd,
        &[&mapped[..], &["--type", "T=bit", "--type", "T=uint[1]"]].concat(),
        "E_CATALOG",
    );
    for private in [
        "std.stream.stage",
        "std.stream.fifo_cell",
        "std.stream.cut_stage",
    ] {
        reject(
            cwd,
            &["show", private, "--std", "--library-root", "stdlib"],
            "E_VISIBILITY",
        );
    }
    let top = run(
        cwd,
        &[
            "stdlib/std/stream/slot.xum",
            "--lib",
            "stdlib/std/stream/stage.xum",
            "--emit",
            "signature",
        ],
    );
    assert!(!top.status.success());
    assert!(String::from_utf8_lossy(&top.stderr).contains("requires T"));
}

#[cfg(feature = "named-data")]
#[test]
fn map_samples_follow_the_selected_key_and_the_real_type_constraints() {
    let dir = TestDir::new("samples");
    let cwd = &dir.0;
    let map = r#"[libraries]
"local.api" = "exports.xum"
"other.api" = "missing.xum"
[samples]
"local.api.route" = { A = "uint[3]", B = "bit" }
"other.api.absent" = { T = "bit" }"#;
    dir.write("sample.toml", map);
    dir.write(
        "exports.xum",
        r#"library api { export route from "route.xum" }"#,
    );
    let module =
        "module route[A:type(uint),B:type](in a:A,in b:B,out x:A,out y:B){drive x=a drive y=b}";
    dir.write("route.xum", module);
    let args = ["--catalog", "sample.toml"];
    let check = [&["check", "local.api"][..], &args].concat();
    let show = [&["show", "local.api.route"][..], &args].concat();
    let result = query(cwd, &check);
    assert_eq!(
        result["samples"],
        json!({"local.api.route":{"A":"uint[3]","B":"bit"}})
    );
    let result = query(cwd, &[&show[..], &["--type", "B=sint[2]"]].concat());
    assert_eq!(result["sample"], json!({"A":"uint[3]"}));
    assert_eq!(result["signature"]["outputs"]["y"]["type"], "sint[2]");
    assert!(reject(
        cwd,
        &[&show[..], &["--type", "A=bit"]].concat(),
        "E_SIGNATURE"
    )
    .contains("E_CONSTRAINT"));
    dir.write("route.xum", &module.replace("x=a", "x=b"));
    assert!(reject(cwd, &check, "E_SIGNATURE").contains("E_TYPE"));
    dir.write("route.xum", module);
    for bad in [
        map.replace("local.api.route", "local.api.missing"),
        map.replace("local.api.route", "not.bound.route"),
        map.replace("A =", "A.B ="),
        map.replace("\"uint[3]\"", "\"\""),
    ] {
        dir.write("sample.toml", &bad);
        reject(cwd, &check, "E_CATALOG");
    }
    dir.write("sample.toml", map);
    assert_eq!(query(cwd, &check)["status"], "ok");
}
