//! Public author-to-project handoff. Expected bytes come from the pad and
//! configuration diagram in experiments/stage184/description, not the pack.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fmt::Write,
    fs,
    path::{Path, PathBuf},
    process::Command,
};

const SOURCE: &str = include_str!("../experiments/stage184/description/device.toml");
const PINS: &str = include_str!("../experiments/stage184/description/examples/pins.json");
const TOP: &str = include_str!("../experiments/stage184/description/examples/demo.xum");
const COMPILE: &[&str] = &["device", "compile", "part", "--out", "packed"];

fn directory(name: &str) -> PathBuf {
    let root = std::env::temp_dir().join(format!("xumi-device-{name}-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    root
}

fn sha256(bytes: impl AsRef<[u8]>) -> String {
    let mut hex = String::new();
    for byte in Sha256::digest(bytes) {
        write!(hex, "{byte:02x}").unwrap();
    }
    hex
}

fn cli(root: &Path, args: &[&str], error: Option<&str>) -> Value {
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(root)
        .args(args)
        .output()
        .unwrap();
    let message = String::from_utf8_lossy(&output.stderr);
    assert_eq!(
        output.status.success(),
        error.is_none(),
        "{args:?}: {message}"
    );
    if let Some(expected) = error {
        assert!(message.contains(expected), "{args:?}: {message}");
        assert!(!message.contains("panicked"));
        assert!(output.stdout.is_empty());
        Value::Null
    } else {
        serde_json::from_slice(&output.stdout).unwrap()
    }
}

#[test]
fn handoff_checks_the_whole_graph_before_use_and_rejects_partial_packages() {
    let root = directory("transfer");
    let source = root.join("part/device.toml");
    fs::write(&source, SOURCE.replace("offsets", "offests")).unwrap();
    cli(&root, COMPILE, Some("offests"));
    assert!(!root.join("packed").exists());

    fs::write(&source, SOURCE).unwrap();
    let report = cli(&root, COMPILE, None);
    assert_eq!(report["schema"], 2);
    assert_eq!(report["revision"], "named-r1");
    for (key, n) in [("wires", 6), ("sites", 4), ("switches", 3), ("bits", 8)] {
        assert_eq!(report[key], n);
    }
    let pack = root.join("packed/device.pir.json");
    assert_eq!(fs::read_dir(root.join("packed")).unwrap().count(), 1);
    let good = fs::read_to_string(&pack).unwrap();
    assert_eq!(
        report["data_sha256"],
        json!({"device.toml":sha256(SOURCE), "device.pir.json":sha256(&good)})
    );
    let json: Value = serde_json::from_str(&good).unwrap();
    assert_eq!(json["format"], "xumi.device");
    assert_eq!(json["version"], 1);
    assert_eq!(json["source"], SOURCE);
    assert_eq!(json["bindings"]["modes"]["lookup"]["ports"]["I0"], "low");
    assert_eq!(json["graph"]["writes"], json!([9, 11, 13]));
    for (from, to) in [(0usize, 2), (1, 3), (4, 5)] {
        let edge = &json["graph"]["edges"][from][0];
        assert_eq!(edge["to"], to);
        assert_eq!(edge["delay_ps"], 7);
    }
    cli(&root, COMPILE, Some("E_OUTPUT"));
    assert_eq!(fs::read_to_string(&pack).unwrap(), good);
    fs::remove_file(&source).unwrap();
    fs::rename(root.join("packed"), root.join("received")).unwrap();
    let pack = root.join("received/device.pir.json");
    let check = &["device", "check", "received"];
    let implement = &[
        "implement",
        "demo.xum",
        "--device-data",
        "received",
        "--pins",
        "pins.json",
        "--out",
        "image",
    ];
    fs::write(root.join("demo.xum"), TOP).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    assert_eq!(cli(&root, check, None), report);

    // Change exactly one field without reserializing the other sections.
    for (before, after, error) in [
        (r#""version":1"#, r#""version":99"#, "expected format"),
        (
            r#""version":1"#,
            r#""version":1,"version":1"#,
            "duplicate field",
        ),
        ("named-r1", "named-r2", "source_sha256"),
        (
            r#""revision":"named-r1""#,
            r#""revision":"named-r2""#,
            "device: canonical",
        ),
        (r#""to":2"#, r#""to":4294967295"#, "graph: canonical"),
        (
            r#""writes":[9,11,13]"#,
            r#""writes":[11,9,13]"#,
            "graph: canonical",
        ),
        (
            r#""index":0"#,
            r#""index":4294967295"#,
            "bindings: canonical",
        ),
    ] {
        let bad = good.replacen(before, after, 1);
        assert_ne!(bad, good);
        fs::write(&pack, bad).unwrap();
        cli(&root, check, Some(error));
        cli(&root, implement, Some(error));
        assert!(!root.join("image").exists());
    }
    fs::write(&pack, &good[..good.len() - 1]).unwrap();
    cli(&root, check, Some("device.pir.json"));
    fs::write(&pack, &good).unwrap();
    fs::write(root.join("received/device.toml"), SOURCE).unwrap();
    cli(&root, check, Some("mixed device formats"));
    fs::remove_file(root.join("received/device.toml")).unwrap();
    let result = cli(&root, implement, None);
    assert_eq!(result["data_sha256"], report["data_sha256"]);
    assert_eq!(fs::read(root.join("image/image.bit")).unwrap(), [0x6e]);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn a_project_locks_identical_source_bytes_across_direct_and_compiled_inputs() {
    let root = directory("lock");
    fs::write(root.join("demo.xum"), TOP.replace("a ^ b", "a & !b")).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    let mut manifest = String::from("version=1\ntop='demo'\nsource='demo.xum'\n[target]\n");
    let descriptor =
        |role: &str| format!("schema=1\nkind='{role}'\nname='{role}'\nversion='1.0.0'\n");
    for role in ["device", "primitive", "toolchain"] {
        writeln!(manifest, "{role}='{role}.toml'").unwrap();
        fs::write(root.join(format!("{role}.toml")), descriptor(role)).unwrap();
    }
    fs::write(root.join("xumi.toml"), manifest).unwrap();
    let lock = |text: &str| {
        let package = format!(
            "{}[config]\npart='demo'\npackage='three'\nfabric_sha256='{}'\n",
            descriptor("device"),
            sha256(text)
        );
        fs::write(root.join("device.toml"), package).unwrap();
        cli(&root, &["project", "xumi.toml", "--write-lock"], None);
    };
    let implement = |dir: &str, out: &str, expected: Option<u8>| {
        cli(
            &root,
            &[
                "implement",
                "xumi.toml",
                "--locked",
                "--device-data",
                dir,
                "--pins",
                "pins.json",
                "--out",
                out,
            ],
            expected.is_none().then_some("fabric_sha256"),
        );
        if let Some(byte) = expected {
            assert_eq!(fs::read(root.join(out).join("image.bit")).unwrap(), [byte]);
        } else {
            assert!(!root.join(out).exists());
        }
    };
    let source = root.join("part/device.toml");
    fs::write(&source, SOURCE).unwrap();
    lock(SOURCE);
    implement("part", "first", Some(0x4e));
    let swapped = SOURCE.replace(r#"["high", "low"]"#, r#"["low", "high"]"#);
    fs::write(&source, &swapped).unwrap();
    let direct = cli(&root, &["device", "check", "part"], None);
    let compiled = cli(&root, COMPILE, None);
    assert_eq!(direct["fabric_sha256"], sha256(&swapped));
    assert_eq!(compiled["fabric_sha256"], direct["fabric_sha256"]);
    for dir in ["part", "packed"] {
        implement(dir, "swapped", None);
    }
    lock(&swapped);
    implement("packed", "swapped", Some(0x2e));
    fs::write(&source, SOURCE).unwrap();
    lock(SOURCE);
    implement("part", "restored", Some(0x4e));
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn legacy_checks_bind_the_switch_file_without_translating_the_device() {
    let root = directory("legacy");
    let switches = root.join("part/switches.bin");
    let bytes: Vec<_> = [0u32, 1, 7, 0]
        .into_iter()
        .flat_map(u32::to_le_bytes)
        .collect();
    let metadata = json!({
        "schema":1, "part":"legacy","package":"pad","revision":"r1",
        "wires":2,"bits":8,"ones":[], "lut_inputs":2,"switches_sha256":sha256(&bytes),
        "recipe":{"order":"msb","crc":"ccitt_false","frames":[{"source":[0,1]}]},
        "sites":[{"name":"in","kind":"input","x":0,"y":0,"pad":"1","resources":[1],"pins":{"O":0}}]
    })
    .to_string();
    fs::write(root.join("part/device.json"), &metadata).unwrap();
    fs::write(&switches, &bytes[..12]).unwrap();
    let check = &["device", "check", "part"];
    cli(&root, check, Some("integrity mismatch"));
    fs::write(switches, &bytes).unwrap();
    let reply = cli(&root, check, None);
    assert_eq!(reply["schema"], 1);
    assert_eq!(reply["fabric_sha256"], sha256(&metadata));
    assert_eq!(
        reply["data_sha256"],
        json!({"device.json":sha256(&metadata),"switches.bin":sha256(&bytes)})
    );
    cli(&root, COMPILE, Some("compile requires a schema 2"));
    assert!(!root.join("packed").exists());
    fs::remove_dir_all(root).unwrap();
}
