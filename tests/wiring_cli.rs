//! Check wiring through the executable against independent origins and bit positions.
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Inputs(PathBuf);

impl Inputs {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi wiring {name} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    fn write(&self, leaf: &str, text: &str) -> String {
        let path = self.0.join(leaf);
        fs::write(&path, text).unwrap();
        path.into_os_string().into_string().unwrap()
    }
}

impl Drop for Inputs {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn run(args: &[&str], code: i32) -> String {
    let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .args(args)
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(code), "{args:?}: {out:?}");
    if code == 0 {
        return String::from_utf8(out.stdout).unwrap();
    }
    assert!(out.stdout.is_empty());
    let error = String::from_utf8(out.stderr).unwrap();
    assert!(error.contains("E_WIRING"), "{error}");
    error
}

fn report(args: &[&str]) -> Value {
    serde_json::from_str(&run(args, 0)).unwrap()
}

#[test]
fn wide_layout_packs_low_first_and_extracts_an_independent_word() {
    let files = Inputs::new("layout");
    let spec = r#"{
        "top":"Layout_Frame",
        "layouts":{"Frame":{"width":129,"fields":[["payload",0,128],["flag",128,1]]}},
        "checks":{
            "Layout_Frame.read_payload":["drive",128,["origin",["field","Frame.payload","raw_word"]]],
            "Layout_Frame.mask_flag":["drive",129,["mask","Frame.flag"]]
        }
    }"#;
    let contract = files.write("layout.json", spec);
    let args = ["wiring", "layout", &contract, "Frame"];
    let module = files.write("frame.xum", &run(&args, 0));
    let rows = files.write(
        "frame.jsonl",
        concat!(
            r#"{"inputs":{"raw_word":3,"value_payload":7,"value_flag":1},"expect":{"#,
            r#""packed_word":340282366920938463463374607431768211463,"read_payload":3,"read_flag":0,"#,
            r#""mask_payload":340282366920938463463374607431768211455,"#,
            r#""mask_flag":340282366920938463463374607431768211456}}"#
        ),
    );
    run(&[&module, "--sim", &rows], 0);
    let result = report(&["wiring", "check", &contract, &module]);
    assert_eq!(
        result["fields"]["Frame.flag"]["mask"],
        "0x100000000000000000000000000000000"
    );
    files.write("layout.json", &spec.replace("128,1]", "127,1]"));
    assert!(run(&args, 1).contains("#/layouts/Frame/fields/1"));
}

#[cfg(feature = "native")]
#[test]
fn generated_instances_resolve_both_directions_and_complete_pin_sets() {
    let check = |contract: &str, code| {
        run(
            &[
                "wiring",
                "check",
                contract,
                "experiments/stage91/composition/fixture/Top.xum",
                "--library-root",
                "experiments/stage91/composition/fixture/blocks",
                "--library-root",
                "experiments/stage91/composition/fixture/storage",
                "-P",
                "N=3",
                "-P",
                "W=3",
            ],
            code,
        )
    };
    let links: Value =
        serde_json::from_str(&check("experiments/stage106/pipeline.json", 0)).unwrap();
    let pins = &links["checked"];
    assert_eq!(pins.as_object().unwrap().len(), 12);
    for (target, alias, source) in [
        ("Top.u[1].a.data", "Top.d[1]", "Top.u[0].b.data"),
        ("Top.u[1].b.ready", "Top.back[1]", "Top.u[2].a.ready"),
    ] {
        let hop = &pins[target]["through"][alias];
        assert_eq!(hop["role"], "bind");
        assert!(hop["references"][0].as_str().unwrap().starts_with(source));
    }
    let path = "experiments/stage92/wiring/pipeline.json";
    let old: Value = serde_json::from_str(&check(path, 0)).unwrap();
    assert_eq!(old["complete"][0], "Top.mirror");
    assert_eq!(old["checked"]["Top.mirror.a.ready"]["role"], "drive");
    assert_eq!(old["checked"]["Top.mirror.b.data"]["role"], "output");
    assert_eq!(old["sources"], links["sources"]);

    let files = Inputs::new("missing");
    let mut spec: Value = serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap();
    spec["checks"]
        .as_object_mut()
        .unwrap()
        .remove("Top.mirror.a.ready");
    let truncated = files.write("missing.json", &spec.to_string());
    assert!(check(&truncated, 1).contains("Top.mirror.a.ready"));
}

#[cfg(feature = "native")]
#[test]
fn typed_links_reject_swapped_payload_and_reverse_status_then_recover() {
    let files = Inputs::new("route");
    let source =
        "module route(sink left: Link, sink right: Link, source north: Link, source south: Link) {
    struct Packet { tag: uint[2], sample: sint[3] }
    enum Status { Empty, Busy, Done }
    interface Link { out data: Packet, in status: Status }
    let saved = left.data
    connect right -> south
    drive north.data = saved
    drive left.status = north.status
}";
    let top = files.write("route.xum", source);
    let contract = files.write(
        "route.json",
        r#"{"top":"route","links":{"route":[["left","north"],["right","south"]]}}"#,
    );
    let args = ["wiring", "check", &contract, &top];
    let good = report(&args);
    assert_eq!(good["checked"]["route.north.data"]["width"], 5);
    assert_eq!(good["checked"]["route.left.status"]["width"], 2);
    for (expected, actual, location) in [
        ("left.data", "right.data", "via route.saved"),
        ("north.status", "south.status", "route.xum:8:"),
    ] {
        files.write("route.xum", &source.replace(expected, actual));
        let error = run(&args, 1);
        for part in [expected, actual, location] {
            assert!(error.contains(part), "{error}");
        }
    }
    files.write("route.xum", source);
    assert_eq!(report(&args), good);
}

#[cfg(all(feature = "named-data", feature = "static-generate"))]
#[test]
fn source_contracts_see_the_last_update_and_its_original_predecessor() {
    let files = Inputs::new("array");
    let spec = r#"{"top":"Trial","checks":{
        "Trial.row[1]":["bind",32,["cat",["slice",31,8,"row[0]"],"lane[0]"]],
        "Trial.row[4]":["bind",32,["cat","lane[3]",["slice",23,0,"row[3]"]]]
    }}"#;
    let contract = files.write("updates.json", spec);
    let args = [
        "wiring",
        "check",
        &contract,
        "experiments/stage144/Trial.xum",
        "-P",
        "N=4",
    ];
    let good = report(&args);
    assert_eq!(good["checked"].as_object().unwrap().len(), 2);
    files.write("updates.json", &spec.replace("row[3]", "row[2]"));
    let err = run(&args, 1);
    assert!(err.contains("row[2]") && err.contains("row[3]"), "{err}");
}
