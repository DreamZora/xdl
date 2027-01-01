//! End-to-end wiring and encoding on a one-byte physical test fixture.
//! High nibble = LUT truth table; low nibble = three switches and one spare.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{fs, path::Path, process::Command};

fn checksum(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut result = String::new();
    for byte in Sha256::digest(bytes) {
        write!(result, "{byte:02x}").unwrap();
    }
    result
}

fn implement(root: &Path, top: &str, dest: &str, error: Option<&str>) {
    let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .current_dir(root)
        .args([
            "implement",
            top,
            "--pins",
            "pins.json",
            "--device-data",
            "parts",
            "--out",
            dest,
        ])
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&result.stderr);
    assert_eq!(result.status.success(), error.is_none(), "{stderr}");
    if let Some(error) = error {
        assert!(stderr.contains(error), "{stderr}");
        assert!(result.stdout.is_empty());
    } else {
        let reply: Value = serde_json::from_slice(&result.stdout).unwrap();
        assert_eq!(reply["implementation"], "native");
        assert_eq!(reply["resources"]["lut"], 1);
        assert_eq!(reply["timing"], "not_verified");
        assert_eq!(reply["image_bytes"], 1);
        let bundle = root.join(dest);
        let report: Value =
            serde_json::from_slice(&fs::read(bundle.join("report.json")).unwrap()).unwrap();
        assert_eq!(reply, report);
        assert!(bundle.join("layout.json").is_file());
        assert!(bundle.join("circuit.json").is_file());
    }
}

#[test]
fn editing_logic_changes_real_configuration_and_failures_never_publish() {
    let temp = std::env::temp_dir().join(format!("xumi-implement-{}", std::process::id()));
    fs::create_dir(&temp).unwrap();
    let root = temp.as_path();
    fs::create_dir(root.join("parts")).unwrap();
    let mut device = json!({
        "schema":1, "part":"demo","package":"three","revision":"1",
        "wires":6,"bits":8,"ones":[], "lut_inputs":2,
        "recipe":{"order":"msb","crc":"ccitt_false","frames":[{"source":[0,1]}]},
        "sites":[
            {"name":"a","kind":"input","x":0,"y":0,"pad":"1","resources":[1],"pins":{"O":0}},
            {"name":"b","kind":"input","x":0,"y":1,"pad":"2","resources":[2],"pins":{"O":1}},
            {"name":"f","kind":"lut","x":1,"y":0,"resources":[3],"pins":{"I0":2,"I1":3,"O":4},
                "params":[[1],[3],[5],[7]]},
            {"name":"q","kind":"output","x":2,"y":0,"pad":"3","resources":[4],"pins":{"I":5}}
        ]
    });
    let pins = json!({"part":"demo","package":"three","pins":{"a":"1","b":"2","q":"3"}});
    let graph: Vec<u8> = [0u32, 2, 7, 1, 9, 1, 3, 7, 1, 11, 4, 5, 7, 1, 13]
        .into_iter()
        .flat_map(u32::to_le_bytes)
        .collect();
    device["switches_sha256"] = json!(checksum(&graph));
    fs::write(root.join("parts/switches.bin"), &graph).unwrap();
    fs::write(root.join("pins.json"), pins.to_string()).unwrap();
    fs::write(
        root.join("xumi.toml"),
        "version = 1\ntop = \"demo\"\nsource = \"demo.xum\"\n",
    )
    .unwrap();
    let source = "module demo(in a: bit, in b: bit, out q: bit) { drive q = a ^ b }\n";
    fs::write(root.join("demo.xum"), source).unwrap();
    // XOR assigns the same value to rows 01 and 10. A duplicate physical
    // address must fail independently of the requested truth values.
    for (field, value) in [
        ("params", json!([[1], [3], [3], [7]])),
        ("writes", json!([3])),
    ] {
        let mut aliased = device.clone();
        aliased["sites"][2][field] = value;
        fs::write(root.join("parts/device.json"), aliased.to_string()).unwrap();
        implement(root, "demo.xum", "first", Some("aliased parameter bit"));
        assert!(!root.join("first").exists());
    }
    fs::write(root.join("parts/device.json"), device.to_string()).unwrap();
    implement(root, "demo.xum", "first", None);
    assert_eq!(fs::read(root.join("first/image.bit")).unwrap(), [0x6e]);
    fs::write(root.join("demo.xum"), source.replace('^', "&")).unwrap();
    implement(root, "xumi.toml", "second", None);
    assert_eq!(fs::read(root.join("second/image.bit")).unwrap(), [0x1e]);
    fs::write(root.join("demo.xum"), source).unwrap();
    implement(root, "demo.xum", "restored", None);
    assert_eq!(fs::read(root.join("restored/image.bit")).unwrap(), [0x6e]);
    implement(root, "demo.xum", "first", Some("E_OUTPUT"));
    assert_eq!(fs::read(root.join("first/image.bit")).unwrap(), [0x6e]);
    let mut wrong = pins.clone();
    wrong["package"] = json!("other");
    fs::write(root.join("pins.json"), wrong.to_string()).unwrap();
    implement(
        root,
        "demo.xum",
        "retry",
        Some("E_DEVICE_DATA: target part/package mismatch"),
    );
    fs::write(root.join("pins.json"), pins.to_string()).unwrap();
    let mut other = graph.clone();
    other[16] = 11;
    fs::write(root.join("parts/switches.bin"), other).unwrap();
    implement(root, "demo.xum", "retry", Some("integrity mismatch"));
    let mut incomplete = device.clone();
    incomplete["switches_sha256"] = json!(checksum(&graph[..40]));
    fs::write(root.join("parts/device.json"), incomplete.to_string()).unwrap();
    fs::write(root.join("parts/switches.bin"), &graph[..40]).unwrap();
    implement(root, "demo.xum", "retry", Some("E_IMPLEMENT"));
    assert!(!root.join("retry").exists());
    fs::write(root.join("parts/switches.bin"), graph).unwrap();
    fs::write(root.join("parts/device.json"), device.to_string()).unwrap();
    let mut manifest = fs::read_to_string(root.join("xumi.toml")).unwrap();
    manifest.push_str("[target]\n");
    for role in ["device", "primitive", "toolchain"] {
        manifest.push_str(&format!("{role} = '{role}.toml'\n"));
        fs::write(
            root.join(format!("{role}.toml")),
            format!("schema = 1\nkind = '{role}'\nname = '{role}'\nversion = '1.0.0'\n"),
        )
        .unwrap();
    }
    fs::write(root.join("xumi.toml"), manifest).unwrap();
    let descriptor = fs::read_to_string(root.join("device.toml")).unwrap();
    for (key, value) in [
        ("part", "other"),
        ("package", "other"),
        ("fabric_sha256", "stale"),
    ] {
        fs::write(
            root.join("device.toml"),
            format!("{descriptor}[config]\n{key} = '{value}'\n"),
        )
        .unwrap();
        implement(root, "xumi.toml", "retry", Some("project target"));
    }
    let identity = checksum(device.to_string().as_bytes());
    fs::write(root.join("device.toml"),format!("{descriptor}[config]\npart = 'demo'\npackage = 'three'\nfabric_sha256 = '{identity}'\n")).unwrap();
    fs::write(root.join("demo.xum"), source).unwrap();
    implement(root, "xumi.toml", "retry", None);
    assert_eq!(fs::read(root.join("retry/image.bit")).unwrap(), [0x6e]);
    fs::remove_dir_all(root).unwrap();
}
