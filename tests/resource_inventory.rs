//! Native declaration counts are independent of any external synthesis.
#[path = "fixtures/mac.rs"]
mod mac;

use serde_json::{json, Value};
use std::process::Command;

fn resources(args: &[&str]) -> Value {
    let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .arg("resources")
        .args(args)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap()
}

#[test]
fn charge_each_mac_instance_but_share_the_definition() {
    let report = resources(&[
        "examples/mac/Mac2.xum",
        "--lib",
        mac::STAGE,
        "--lib",
        mac::PRODUCT,
    ]);
    let product = if cfg!(feature = "full-product") {
        "Mul8"
    } else {
        "Mul8$W$8"
    };
    assert_eq!(
        report["paths"],
        json!({
            "Mac2":"Mac2", "Mac2.first":"Mac1", "Mac2.second":"Mac1",
            "Mac2.first.mul":product, "Mac2.second.mul":product
        })
    );
    let defs = &report["definitions"];
    assert_eq!(defs.as_object().unwrap().len(), 3);
    assert_eq!(defs["Mac2"]["children"]["second"]["at"]["line"], 11);
    assert_eq!(defs["Mac2"]["local"]["state_bits"], 0);
    assert_eq!(defs["Mac1"]["local"]["register_bits"], 48);
    assert_eq!(defs["Mac1"]["items"]["result"]["width"], 32);
    assert_eq!(report["estimate"]["state_bits"], 96);
    assert_eq!(report["generic"], json!({}));
}

#[test]
fn distinguish_masked_ram_read_register_rom_and_latch() {
    let ram = resources(&["examples/storage/ram.xum", "-P", "D=3"]);
    let stats = &ram["estimate"];
    assert_eq!(stats["storage_bits"], 24);
    assert_eq!(stats["read_register_bits"], 8);
    assert_eq!(stats["state_bits"], 32);
    let cells = &ram["definitions"]["Ram"]["items"]["cells"];
    assert_eq!(cells["mode"], "read_old");
    assert_eq!(cells["masked"], true);
    assert_eq!(cells["read_enable"], true);
    assert_eq!(cells["read_at"]["line"], 10);
    assert_eq!(cells["write_at"]["line"], 11);

    let rom = resources(&[
        "examples/storage/rom.xum",
        "--image",
        "CODE=examples/storage/rom.hex",
    ]);
    assert_eq!(rom["estimate"]["state_bits"], 24);
    assert_eq!(rom["estimate"]["write_ports"], 0);
    let table = &rom["definitions"]["Rom"]["items"]["table"];
    assert_eq!(table["image"], "CODE");
    assert_eq!(table["write_at"], Value::Null);
    assert_eq!(table["latency"], 0);
    let latch = resources(&["examples/clocks/high.xum"]);
    assert_eq!(latch["estimate"]["latch_bits"], 1);
    assert_eq!(latch["estimate"]["register_bits"], 0);
}

#[test]
fn count_both_synchronizer_stages_and_only_owned_release_chains() {
    let report = resources(&[
        "examples/stage8c/Relay.xum",
        "--lib",
        "examples/stage8c/Consumer.xum",
        "--lib",
        "examples/stage8c/Producer.xum",
        "--lib",
        "examples/storage/async_fifo.xum",
    ]);
    assert_eq!(
        report["estimate"],
        json!({
            "register_bits":52, "synchronizer_bits":16, "reset_release_bits":4,
            "latch_bits":0, "storage_bits":32, "read_register_bits":0,
            "state_bits":104, "banks":1, "read_ports":1, "write_ports":1,
        })
    );
    let defs = &report["definitions"];
    assert_eq!(defs["Relay"]["local"]["reset_release_bits"], 4);
    let queue = &defs["AsyncFifo$W$8$D$4"];
    assert_eq!(queue["local"]["reset_release_bits"], 0);
    let items = &queue["items"];
    assert_eq!(items["link$slots"]["domain"], "src");
    assert_eq!(items["link$slots"]["read_domain"], "dst");
    assert_eq!(items["link$rgray_sync"], items["xumi$link$rgray_sync$meta"]);
    assert_eq!(items["link$rgray_sync"]["width"], 3);
}
