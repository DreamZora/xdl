//! Follow storage from local expression IDs to Xumi names and output locations.
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::project::{Build, Project};

const RAM: &str = include_str!("../examples/storage/ram.xum");

fn unit(text: &str) -> Build {
    Project::default()
        .build(
            &BTreeMap::from([("top".into(), text.into())]),
            "top",
            &Default::default(),
        )
        .unwrap()
}

fn line<'a>(text: &'a str, at: &Value) -> &'a str {
    text.lines()
        .nth(at["line"].as_u64().unwrap() as usize - 1)
        .unwrap()
}

fn token<'a>(text: &'a str, at: &Value) -> &'a str {
    let column = |key: &str| at[key].as_u64().unwrap() as usize - 1;
    &line(text, at)[column("column")..column("end_column")]
}

#[test]
fn roots_are_local_in_ir_and_navigable_in_both_rtl_files() {
    for mode in ["read_old", "read_new"] {
        let text = RAM.replace("read_old", mode);
        let build = unit(&text);
        let graph = &build.dump()["definitions"]["Ram"];
        assert!(graph["signature"].get("memories").is_none());
        let bank = &graph["memories"]["cells"];
        assert_eq!(bank["kind"], "ram");
        assert_eq!(bank["width"], 8);
        assert_eq!(bank["depth"], 5);
        assert_eq!(bank["address_width"], 3);
        assert_eq!(bank["domain"], "default");
        assert_eq!(bank["read"]["mode"], mode);
        assert_eq!(bank["read"]["latency"], 1);
        assert_eq!(bank["read"]["result"], "result");
        assert_eq!(token(&text, &bank["read"]["at"]), mode);
        assert!(bank["initial_sha256"].is_null());
        for comments in [true, false] {
            let map = build.rtl_map(comments, false).unwrap();
            assert!(map.get("images").is_none());
            let def = &map["definitions"]["Ram"];
            assert_eq!(def["domains"], graph["domains"]);
            let mapped = &def["memories"]["cells"];
            assert_eq!(token(&text, &mapped["source"]), "cells");
            assert_eq!(token(&text, &mapped["width_at"]), "W");
            assert_eq!(token(&text, &mapped["depth_at"]), "D");
            for design in [graph, def] {
                let signal = &design["signals"]["result"];
                assert_eq!(signal["role"], "read_port");
                assert_eq!(signal["memory"], "cells");
            }
            for target in ["sv", "v"] {
                let rtl = build.rtl(target, comments, false).unwrap();
                assert_eq!(token(&rtl, &mapped[target]), "cells");
                assert_eq!(token(&rtl, &def["signals"]["result"][target]), "result");
                for (reg, origin, msb) in [
                    ("old_q", "read_new", 7),
                    ("hit_q", "read_new", 0),
                    ("data_q", "wdata", 7),
                    ("mask_q", "mask", 7),
                ] {
                    let name = format!("xumi$cells$ram${reg}");
                    let node = &def["generated"][&name];
                    if cfg!(feature = "experimental-ram-forwarding") && mode == "read_new" {
                        assert_eq!(node["role"], reg);
                        assert_eq!(node["msb"], msb);
                        assert_eq!(token(&text, &node["source"]), origin);
                        assert_eq!(token(&rtl, &node[target]), name);
                    } else {
                        assert!(node.is_null());
                    }
                }
                for (port, field, signal) in [
                    ("read", "address", "raddr"),
                    ("read", "enable", "re"),
                    ("write", "address", "waddr"),
                    ("write", "data", "wdata"),
                    ("write", "enable", "we"),
                    ("write", "mask", "mask"),
                ] {
                    let id = bank[port][field].as_u64().unwrap() as usize;
                    assert_eq!(graph["nodes"][id]["signal"], signal);
                    let pin = &mapped[port][field];
                    assert_eq!(pin["references"], json!([signal]));
                    assert_eq!(token(&text, &pin["source"]), signal);
                    assert_eq!(token(&rtl, &pin[target]), signal);
                }
            }
            build.verify_rtl_map(&map, comments, false).unwrap();
        }
    }
}

#[test]
fn absent_ports_and_storage_free_modules_remain_distinct() {
    let fifo = unit(include_str!("../examples/storage/fifo.xum"));
    let map = fifo.rtl_map(false, false).unwrap();
    let bank = &map["definitions"]["Fifo"]["memories"]["cells"];
    assert_eq!(bank["read"]["mode"], "read_now");
    assert_eq!(bank["read"]["latency"], 0);
    assert!(bank["read"]["enable"].is_null());
    assert!(bank["write"]["mask"].is_null());
    let bare = unit("module Bare(in a:bit, out q:bit) { drive q=a }");
    let map = bare.rtl_map(false, false).unwrap();
    for document in [&map, &bare.dump()] {
        assert!(document["definitions"]["Bare"].get("memories").is_none());
        assert!(document.get("images").is_none());
    }
    assert!(map["definitions"]["Bare"].get("domains").is_none());
}

const ROM: &str = "module Words(in clk:clock, in rst:bit, in addr:uint[2], out q:uint[9]) {
    sync rising(clk) reset high(rst) {
        rom cells: uint[9] depth 3 init BOOT
        port result = read_now(cells, addr)
        drive q = result
    }
}";
const TOP: &str = "module Top(in clk:clock, in rst:bit, in addr:uint[2], out q:uint[9]) {
    sync rising(clk) reset high(rst) {
        inst reader = Words(clk=clk,rst=rst,addr=addr)
        drive q = reader.q
    }
}";

fn rom(project: &mut Project, boot: &str) -> Build {
    let files = BTreeMap::from([("top".into(), TOP.into()), ("rom".into(), ROM.into())]);
    let images = BTreeMap::from([("BOOT".into(), boot.into()), ("OTHER".into(), "0".into())]);
    project
        .build_with_images(&files, "top", &Default::default(), &[], &images)
        .unwrap()
}

#[test]
fn words_and_original_image_are_hashed_separately_and_stale_inputs_located() {
    let mut project = Project::default();
    let first = rom(&mut project, "001\n123\n1ff\n");
    let revised = rom(&mut project, "1 // first\n123\n1ff\n");
    let changed = rom(&mut project, "1\n123\n1fe\n");
    let map = first.rtl_map(false, false).unwrap();
    assert_eq!(map["paths"]["Top.reader"], "Words");
    assert_eq!(
        map["images"],
        json!({"BOOT":"aa402f84e97576834f5b8a4684a96d2324fcf899e9d8e51df1056919f5922b17"})
    );
    let bank = &map["definitions"]["Words"]["memories"]["cells"];
    assert_eq!(bank["image"], "BOOT");
    assert_eq!(token(ROM, &bank["init_at"]), "BOOT");
    assert_eq!(bank["kind"], "rom");
    assert!(bank["write"].is_null());
    // SHA-256 over bytes 01 00 23 01 ff 01, including the ninth bit per word.
    assert_eq!(
        bank["initial_sha256"],
        "aa3e946e51b04338fad527b5473ae7e4628188023300d2d1e3a60e7d0c08413a"
    );
    let digest =
        |b: &Build| b.dump()["definitions"]["Words"]["memories"]["cells"]["initial_sha256"].clone();
    assert_eq!(digest(&revised), bank["initial_sha256"]);
    assert_ne!(digest(&changed), bank["initial_sha256"]);
    assert_eq!(
        revised.rtl_map(false, false).unwrap()["outputs"],
        map["outputs"]
    );
    first.verify_rtl_map(&map, false, false).unwrap();
    for stale in [&revised, &changed] {
        let err = stale.verify_rtl_map(&map, false, false).unwrap_err();
        assert_eq!(err.code, "E_STALE_MAP");
        assert_eq!(err.source.as_deref(), Some("rom"));
        assert_eq!(err.at.line, 3);
        assert!(err.message.contains("BOOT"));
    }
}

#[test]
fn direct_outputs_locate_the_cell_and_each_physical_word() {
    for (build, symbol, depth) in [
        (unit(RAM), "Ram", 5),
        (rom(&mut Project::default(), "1\n2\n3"), "Words", 3),
    ] {
        for comments in [true, false] {
            let mut map = build.netmap(comments).unwrap();
            let bank = &map["definitions"][symbol]["memories"]["cells"];
            let il = build.rtl("rtlil", comments, false).unwrap();
            let gates = build.rtl("gates", comments, false).unwrap();
            let cell = &bank["rtlil"];
            assert_eq!(
                line(&il, cell).trim(),
                format!("cell $mem_v2 {}", cell["name"].as_str().unwrap())
            );
            let words = bank["gates"]["words"].as_array().unwrap();
            assert_eq!(words.len(), depth);
            for (i, word) in words.iter().enumerate() {
                let name = format!("xumi$cells${i}");
                assert_eq!(word["name"], name);
                assert!(line(&gates, word).trim().ends_with(&name));
            }
            build.verify_netmap(&map, comments).unwrap();
            map["definitions"][symbol]["memories"]["cells"]["gates"]["words"][0]["line"] = json!(0);
            assert_eq!(
                build.verify_netmap(&map, comments).unwrap_err().code,
                "E_STALE_MAP"
            );
        }
    }
}

#[test]
fn word_forwarding_has_named_state_only_for_new_reads() {
    let enabled = cfg!(feature = "experimental-rtlil-forwarding");
    for (port, eligible) in [
        ("read_old(cells, raddr, re)", false),
        ("read_now(cells, raddr)", false),
        ("read_new(cells, raddr, re)", true),
    ] {
        for masked in [true, false] {
            let mut text = RAM.replace("read_old(cells, raddr, re)", port);
            if !masked {
                text = text.replace("we, mask)", "we)");
            }
            let build = unit(&text);
            for comments in [true, false] {
                let map = build.netmap(comments).unwrap();
                let net = &map["definitions"]["Ram"]["netlists"];
                let il = build.rtl("rtlil", comments, false).unwrap();
                let gates = build.rtl("gates", comments, false).unwrap();
                assert!(!gates.contains("$previous_q"));
                assert_eq!(il.matches("cell $mem_v2 ").count(), 1);
                let flops = if eligible && enabled {
                    6
                } else {
                    usize::from(!port.starts_with("read_now"))
                };
                assert_eq!(il.matches("cell $sdff ").count(), flops);
                for (field, origin, width) in [
                    ("old_q", "read_new", 8),
                    ("same_q", "read_new", 1),
                    ("data_q", "cells", 8),
                    ("lanes_q", "cells", 8),
                    ("previous_q", "read_new", 8),
                    ("re_q", "read_new", 1),
                ] {
                    let name = format!("xumi$cells$ram${field}");
                    let wire = &net["rtlil"]["wires"][&name];
                    if !(enabled && eligible) {
                        assert!(wire.is_null());
                        continue;
                    }
                    assert_eq!(token(&text, &wire["source"]), origin);
                    assert_eq!(wire["msb"], width - 1);
                    assert!(line(&il, wire).ends_with(&name));
                    let driver = net["rtlil"]["cells"]
                        .as_object()
                        .unwrap()
                        .values()
                        .find(|c| c["output"] == format!("\\{name}"))
                        .unwrap();
                    assert_eq!(driver["type"], "$sdff");
                    assert_eq!(driver["source"], wire["source"]);
                }
                build.verify_netmap(&map, comments).unwrap();
            }
        }
    }
}

// A $mem_v2 count alone cannot tell whether a synchronous primitive can
// absorb the output FF, or whether the port forwards a simultaneous write.
#[cfg(not(feature = "experimental-rtlil-forwarding"))]
#[test]
#[ignore = "set XUMI_YOSYS to an explicit Yosys executable"]
fn whole_word_read_new_is_a_clocked_transparent_port_after_memory_dff() {
    use std::{env, fs, path::PathBuf, process::Command};

    let yosys = PathBuf::from(env::var_os("XUMI_YOSYS").unwrap())
        .canonicalize()
        .unwrap();
    for depth in [255, 256] {
        let text = RAM
            .replace("read_old", "read_new")
            .replace("we, mask)", "we)")
            .replace("D: pos = 5", &format!("D: pos = {depth}"))
            .replace("W: pos = 8", "W: pos = 16");
        let build = unit(&text);
        for (target, reader) in [
            ("v", "read_verilog"),
            ("sv", "read_verilog -sv"),
            ("rtlil", "read_rtlil"),
        ] {
            let dir = env::temp_dir().join(format!("xumi-whole-word-{}", std::process::id()));
            fs::create_dir(&dir).unwrap();
            fs::write(dir.join("ram"), build.rtl(target, true, false).unwrap()).unwrap();
            let script = format!("{reader} ram; proc; opt; memory_dff; opt_clean; memory_collect; check -assert; write_json");
            let result = Command::new(&yosys)
                .current_dir(&dir)
                .args(["-qp", &script])
                .output();
            fs::remove_dir_all(&dir).unwrap();
            let out = result.unwrap();
            assert!(out.status.success(), "{out:?}");
            let net: Value = serde_json::from_slice(&out.stdout).unwrap();
            let ram = net["modules"]["Ram"]["cells"]
                .as_object()
                .unwrap()
                .values()
                .find(|v| v["type"] == "$mem_v2")
                .unwrap();
            for flag in ["RD_CLK_ENABLE", "RD_TRANSPARENCY_MASK"] {
                assert_eq!(
                    ram["parameters"][flag], "1",
                    "{target}, depth={depth}, {flag}"
                );
            }
        }
    }
}
