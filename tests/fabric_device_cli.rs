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
    let query = &["device", "inspect", "part", "--wire-id", "1"];
    let wire = &cli(&root, query, None)["matches"][0];
    assert_eq!(wire["wire_id"], 1);
    assert_eq!(wire["wire"], Value::Null);
    assert_eq!(
        wire["incoming"],
        json!([{
            "from":null,"from_id":0,"index":0,"switch":null,"line":null,"invert":false
        }])
    );
    cli(
        &root,
        &["device", "inspect", "part", "--wire", "1"],
        Some("use --wire-id"),
    );
    cli(&root, COMPILE, Some("compile requires a schema 2"));
    assert!(!root.join("packed").exists());
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn both_solvers_recheck_shared_claims_and_recover_from_a_capacity_error() {
    use xumi::fabric::{
        description,
        pir::{Algorithm, Fabric, Mapping, Negotiated, Synthesis},
    };
    let design = xumi::compile("demo.xum", TOP, &Default::default()).unwrap();
    let view = Synthesis {
        design: &design,
        timing: &Default::default(),
    };
    let pins = serde_json::from_value(serde_json::from_str::<Value>(PINS).unwrap()["pins"].take())
        .unwrap();
    let legal = SOURCE
        .replace("bits = 8", "bits = 8\npools = { bus = 2 }")
        .replacen("[[switches]]", "[[switches]]\nclaims = { bus = 1 }", 2);
    let one = description::compile(&legal.replace("bus = 2", "bus = 1")).unwrap();
    let mut two = description::compile(&legal).unwrap();
    // This is only a placement hint, not the actual table capacity.
    two.device.lut_inputs = usize::MAX;
    let bare = view
        .implement(&one.device, &one.graph, &pins, 1)
        .err()
        .unwrap();
    assert!(bare.contains("original bindings"), "{bare}");
    let circuit = xumi::fabric::synth::synthesize(&design, &one.device).unwrap();
    let indexed = Fabric::from_description(&one);
    let proposed = || {
        Mapping {
            fabric: &indexed,
            circuit: &circuit,
            pins: &pins,
        }
        .solve(&Negotiated, 1)
        .unwrap()
    };
    assert!(proposed().verify().is_err());
    assert!(proposed()
        .verify_with(&two.bindings, view.timing)
        .err()
        .unwrap()
        .contains("differ"));
    let over = proposed()
        .verify_with(&one.bindings, view.timing)
        .err()
        .unwrap();
    assert!(over.contains("pool bus"), "{over}");
    assert!(view
        .run_indexed(&indexed, &Value::Null, &pins, 1, None, None)
        .is_err());
    let accepted = Fabric::from_description(&two);
    let layout = Mapping {
        fabric: &accepted,
        circuit: &circuit,
        pins: &pins,
    }
    .solve(&Negotiated, 1)
    .unwrap();
    assert_eq!(
        layout
            .verify_with(&two.bindings, view.timing)
            .unwrap()
            .encode()
            .unwrap(),
        [0x6e]
    );
    for solver in [Algorithm::Negotiated, Algorithm::Branch { threads: 2 }] {
        let run = |target| view.run_with(target, &pins, 1, None, Some(solver));
        let first = run(&two).unwrap();
        assert_eq!(first.image, [0x6e]);
        let error = run(&one).err().expect("both inputs consume one bus slot");
        assert!(error.contains("pool bus"), "{error}");
        assert_eq!(run(&two).unwrap().image, first.image);
    }
}

#[test]
fn a_solver_cannot_ignore_exclusions_or_modify_the_session_index() {
    use xumi::fabric::{
        description,
        pir::{Fabric, Mapping, Negotiated, Solver},
        synth, Layout,
    };
    struct Replay(Layout);
    impl Solver for Replay {
        fn propose(&self, _: &Mapping<'_>, _: u64) -> Result<Layout, String> {
            Ok(self.0.clone())
        }
    }
    let desc = description::compile(SOURCE).unwrap();
    let design = xumi::compile("demo.xum", TOP, &Default::default()).unwrap();
    let circuit = synth::synthesize(&design, &desc.device).unwrap();
    let pins = serde_json::from_value(serde_json::from_str::<Value>(PINS).unwrap()["pins"].take())
        .unwrap();
    let original = Fabric::from_description(&desc).for_session();
    let blocked = original.with_disabled_switches(&["q".into()]).unwrap();
    let restored = blocked.with_disabled_switches(&[]).unwrap();
    let replay = Replay(
        Negotiated
            .propose(
                &Mapping {
                    fabric: &original,
                    circuit: &circuit,
                    pins: &pins,
                },
                1,
            )
            .unwrap(),
    );
    for (fabric, disabled) in [(&blocked, true), (&original, false), (&restored, false)] {
        assert_eq!(
            fabric.incoming().disabled_switch(4, 0),
            disabled.then_some("q")
        );
        let result = Mapping {
            fabric,
            circuit: &circuit,
            pins: &pins,
        }
        .solve(&replay, 1)
        .unwrap()
        .verify_with(&desc.bindings, &Default::default());
        if disabled {
            let error = result.err().expect("must check the requested exclusions");
            assert!(
                error.contains("disabled_switches") && error.contains("\"q\""),
                "{error}"
            );
        } else {
            assert_eq!(result.unwrap().encode().unwrap(), [0x6e]);
        }
    }
}

#[test]
fn named_choice_identity_survives_switch_renumbering() {
    let root = directory("renumber");
    let lanes = Path::new("experiments/stage185/hardware/lanes");
    for file in ["pins.json", "lanes.xum"] {
        fs::copy(lanes.join(file), root.join(file)).unwrap();
    }
    let original = fs::read_to_string(lanes.join("device.toml")).unwrap();
    let (device, timing) = original.split_once("[scenarios]").unwrap();
    let mut sections = device.split("[[switches]]");
    let mut reversed = String::from(sections.next().unwrap());
    for switch in sections.collect::<Vec<_>>().into_iter().rev() {
        reversed.push_str("[[switches]]");
        reversed.push_str(switch);
    }
    reversed.push_str("[scenarios]");
    reversed.push_str(timing);
    let choose = |out: &str, source: &str| {
        fs::write(root.join("part/device.toml"), source).unwrap();
        let result = cli(
            &root,
            &[
                "implement",
                "lanes.xum",
                "--device-data",
                "part",
                "--pins",
                "pins.json",
                "--opt",
                "balanced-2",
                "--out",
                out,
            ],
            None,
        );
        let image = fs::read(root.join(out).join("image.bit")).unwrap();
        assert_eq!(image, [0, 0, 0, 0, 0, 0, 0x6e, 0, 0]);
        result["optimization"].clone()
    };
    let before = choose("before", &original);
    let after = choose("after", &reversed);
    for key in ["winner", "runner_up", "candidates"] {
        assert_eq!(before[key], after[key]);
    }
    assert!(before["winner"].as_str().unwrap().contains("a6"));
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn exclusive_functions_need_a_distinguishing_selector_even_without_parameters() {
    let root = directory("ambiguous");
    let (pads, _) = SOURCE.split_once("[modes.lookup]").unwrap();
    let (_, sites) = SOURCE.split_once("[[sites]]").unwrap();
    let sites = sites.replace("base = 0", "writes = [{bit=7,value=false}]");
    let modes = r#"
[modes.lookup]
role = "fixed"
inputs = ["low","high"]
output = "z"
truth = "0110"
[modes.fixed_and]
role = "fixed"
inputs = ["low","high"]
output = "z"
truth = "0001"
[[sites]]
name = "second_function"
mode = "fixed_and"
x=1
y=0
resources=["core"]
pins={low="south",high="north",z="source"}
writes = [{bit=7,value=true}]
"#;
    let part = format!("{pads}{modes}\n[[sites]]{sites}");
    let path = root.join("part/device.toml");
    for bad in [
        part.replace("writes = [{bit=7,value=true}]", ""),
        part.replace("bit=7,value=true", "bit=7,value=false"),
        part.replace("bit=7,value=true", "bit=3,value=true"),
    ] {
        fs::write(&path, bad).unwrap();
        cli(
            &root,
            &["device", "check", "part"],
            Some("no distinguishing selector"),
        );
    }
    fs::write(&path, part).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    for (label, op, expected) in [
        ("xor", "^", 0x8e),
        ("and", "&", 0x8f),
        ("restored", "^", 0x8e),
    ] {
        fs::write(root.join("demo.xum"), TOP.replace('^', op)).unwrap();
        cli(
            &root,
            &[
                "implement",
                "demo.xum",
                "--device-data",
                "part",
                "--pins",
                "pins.json",
                "--out",
                label,
            ],
            None,
        );
        let image = fs::read(root.join(label).join("image.bit")).unwrap();
        assert_eq!(image, [expected]);
        for (a, b) in [(0, 0), (0, 1), (1, 0), (1, 1)] {
            let recovered = if image[0] & 1 == 0 { a ^ b } else { a & b };
            assert_eq!(recovered, if op == "^" { a ^ b } else { a & b });
        }
    }
    let memory = include_str!("../experiments/stage190/storage/device.toml");
    let bad = memory.replace("bit=16,value=true", "bit=16,value=false");
    let error = xumi::fabric::description::compile(&bad).unwrap_err();
    assert!(
        error.contains("lower_forward") && error.contains("lower_plain"),
        "{error}"
    );
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn packet_checks_are_derived_identically_from_compiled_and_direct_device_data() {
    let root = directory("transport");
    let source = include_str!("../experiments/stage191/blocks/device.toml");
    fs::write(root.join("part/device.toml"), source).unwrap();
    fs::write(root.join("demo.xum"), TOP).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    let pack = cli(&root, COMPILE, None);
    assert_eq!(cli(&root, &["device", "check", "packed"], None), pack);
    let produce = |device: &str, name: &str| {
        cli(
            &root,
            &[
                "implement",
                "demo.xum",
                "--device-data",
                device,
                "--pins",
                "pins.json",
                "--out",
                name,
            ],
            None,
        );
        fs::read(root.join(name).join("image.bit")).unwrap()
    };
    let original = produce("part", "direct");
    fs::remove_file(root.join("part/device.toml")).unwrap();
    assert_eq!(produce("packed", "received"), original);
    assert_eq!(original.len(), 1260);
    assert_eq!(&original[77..84], &[0, 16, 0x53, 0x13, 0, 56, 0x6e]);
    fs::remove_dir_all(root).unwrap();
}
