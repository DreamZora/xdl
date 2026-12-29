//! Query source headers and elaborate exports without invoking xdl_tools.
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

fn run(cwd: &Path, args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_xdl"))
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
            "demo.samples=examples/sampling/samples.xdl",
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
        let path = std::env::temp_dir().join(format!("xdl-catalog-{name}-{}", std::process::id()));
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
"local.module" = "top '文件'.xdl"
"other.module" = "other.xdl"
"unrelated.key" = "missing.xdl"
"#,
    );
    dir.write(
        "top '文件'.xdl",
        r#"library blocks {
        export cell from "root.xdl"
        private helper from "helper.xdl"
    }"#,
    );
    dir.write(
        "other.xdl",
        r#"library blocks { export cell from "other_cell.xdl" }"#,
    );
    dir.write(
        "root.xdl",
        "import other.module as b
        module cell[W:pos=4](in d:uint[W],out q:uint[W]) where W<=8 {
            inst h=helper[W=W](d=d)
            inst peer=b.cell[W=W](d=h.q)
            drive q=peer.q
        }",
    );
    dir.write(
        "helper.xdl",
        "module helper[W:pos=4](in d:uint[W],out q:uint[W]) {drive q=d}",
    );
    dir.write(
        "other_cell.xdl",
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
        err.contains("E_CONSTRAINT") && err.contains("root.xdl:"),
        "{err}"
    );
    let select = ["select", "--catalog", "mapping.toml", "local.module"];
    let flags = query(cwd, &select);
    assert_eq!(
        flags,
        json!([
            "--library",
            "local.module=top '文件'.xdl",
            "--library",
            "other.module=other.xdl"
        ])
    );
    dir.write(
        "app.xdl",
        "import local.module as a
        module app(in x:uint[4], out y:uint[4]) {inst u=a.cell(d=x) drive y=u.q}",
    );
    dir.write(
        "input.jsonl",
        "{\"inputs\":{\"x\":15},\"expect\":{\"y\":0}}\n",
    );
    let mut args = vec!["app.xdl", "--sim", "input.jsonl"];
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
    dir.write("root.xdl", "module cell(???");
    assert!(
        query(cwd, &[&["list"][..], &keys].concat())["local.module"]["exports"]["cell"].is_object()
    );
    assert!(reject(cwd, &[&["check"][..], &keys].concat(), "E_SIGNATURE").contains("E_SYNTAX"));
    fs::remove_file(cwd.join("helper.xdl")).unwrap();
    reject(cwd, &[&["list"][..], &keys].concat(), "E_IO");
}

#[test]
fn an_explicit_rom_image_is_used_to_check_the_public_module() {
    let dir = TestDir::new("image");
    dir.write("table.xdl", r#"library table {export Rom from "rom.xdl"}"#);
    dir.write("rom.xdl", include_str!("../examples/storage/rom.xdl"));
    dir.write("rom.hex", include_str!("../examples/storage/rom.hex"));
    let args = [
        "show",
        "vendor.table.Rom",
        "--library",
        "vendor.table=table.xdl",
    ];
    assert!(reject(&dir.0, &args, "E_SIGNATURE").contains("E_IMAGE"));
    let data = query(&dir.0, &[&args[..], &["--image", "CODE=rom.hex"]].concat());
    assert_eq!(data["signature"]["outputs"]["q"]["type"], "uint[8]");
}

#[test]
fn malformed_keys_and_accidental_implicit_bindings_do_not_open_files() {
    let dir = TestDir::new("missing");
    let cwd = &dir.0;
    dir.write("bad.toml", "[libraries]\nfoo.bar='missing.xdl'");
    reject(cwd, &["list", "--catalog", "bad.toml"], "E_LIBRARY");
    dir.write("bad.toml", "[libraries]\nx='/absolute.xdl'");
    reject(cwd, &["list", "--catalog", "bad.toml"], "E_LIBRARY");
    dir.write("bad.toml", "[other]\nx='missing.xdl'");
    reject(cwd, &["list", "--catalog", "bad.toml"], "E_CATALOG");
    reject(cwd, &["list", "--library-root", "."], "E_CATALOG");
    reject(cwd, &["list", "--std"], "E_CATALOG");
    reject(cwd, &["list", "--library", "a..b=unknown.xdl"], "E_LIBRARY");
    reject(
        cwd,
        &[
            "list",
            "--library",
            "x=lib.xdl",
            "--library",
            "x=second.xdl",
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
    let old = query(cwd, &["list", "--catalog", "xdl_tools/catalog/std.toml"]);
    assert_eq!(shipped, old);
    let roots = query(cwd, &["select", "--library-root", "stdlib", "std.bits"]);
    assert_eq!(roots, json!(["--library", "std.bits=stdlib/std/bits.xdl"]));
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
    assert_eq!(checked["checked"].as_object().unwrap().len(), 22);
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
