//! Generated domain wiring is private to project rendering. Inspect both the
//! source-side IR and the physical connections in each of the four outputs.
use serde_json::json;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use xumi::project::{Build, Project};

const TARGETS: [&str; 4] = ["sv", "v", "rtlil", "gates"];
const FIFO: &str = include_str!("../examples/storage/async_fifo.xum");
const EVENT: &str = include_str!("../examples/storage/event.xum");
const WRAP: &str = "module Wrap(in i: clock, in o: clock, in rn: reset,
    in go: bit @producer, in taken: bit @consumer, out ack: bit @producer, out valid: bit @consumer) {
    domain consumer = falling(o) reset async_sync low(rn)
    domain producer = rising(i) reset async_sync low(rn)
    sync producer {
        inst e = EventBridge(clk_src = i, clk_dst = o, rst_n = rn, valid_in = go, ready_out = taken)
        drive ack = e.ready_in
    }
    sync consumer {
        drive valid = e.valid_out
    }
}
";

fn mapped(build: &Build, comments: bool) -> serde_json::Value {
    let map = build.netmap(comments).unwrap();
    for target in TARGETS {
        let text = build.rtl(target, comments, false).unwrap();
        assert_eq!(
            map["outputs"][target]["sha256"],
            Sha256::digest(text.as_bytes())
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect::<String>()
        );
        assert_eq!(map["outputs"][target]["lines"], text.lines().count());
    }
    map
}

#[test]
fn full_gray_width_reaches_both_flops_and_the_memory_uses_the_sender_clock() {
    // Swap both clock phases and the reset polarity in the second case.
    for (depth, width, reverse) in [(2u32, 2, false), (8, 4, true)] {
        let source = if reverse {
            FIFO.replace("rising(clk_src)", "falling(clk_src)")
                .replace("falling(clk_dst)", "rising(clk_dst)")
                .replace("low(rst_n)", "high(rst_n)")
        } else {
            FIFO.to_string()
        };
        let build = Project::default()
            .build(
                &[("fifo".into(), source)].into(),
                "fifo",
                &[("D".into(), depth.into())].into(),
            )
            .unwrap();
        let raw = build.dump();
        let ir = &raw["definitions"]["AsyncFifo"];
        let map = mapped(&build, true);
        let d = &map["definitions"]["AsyncFifo"];
        assert_eq!(d["memories"]["link$slots"]["domain"], "src");
        assert_eq!(d["signals"]["link$head"]["domain"], "dst");
        assert_eq!(d["signals"]["link$writer_up"]["role"], "released");
        assert_eq!(d["signals"]["link$reader_up"]["domain"], "dst");
        for prefix in ["w", "r"] {
            let crossing = format!("link${prefix}gray_sync");
            let meta = format!("xumi${crossing}$meta");
            for stage in [&meta, &crossing] {
                let signal = &ir["signals"][stage];
                assert_eq!(signal["width"], width);
                for driver in ["next", "reset_value"] {
                    let index = signal[driver].as_u64().unwrap() as usize;
                    assert_eq!(ir["nodes"][index]["width"], width);
                }
            }
            assert_eq!(d["generated"][&meta]["msb"], width - 1);
            for target in ["sv", "v"] {
                let text = build.rtl(target, true, false).unwrap();
                assert!(text.contains(&format!("reg [{}:0] {meta};", width - 1)));
                assert!(text.contains(&format!("{meta} <= {width}'d0;")));
                assert!(text.contains("!xumi$src$reset && xumi$link$slots$ram$we"));
            }
            for target in ["rtlil", "gates"] {
                let point = &d["netlists"][target]["wires"][&meta];
                assert_eq!(point["msb"], width - 1);
                let line = point["line"].as_u64().unwrap() as usize;
                let text = build.rtl(target, true, false).unwrap();
                assert!(text
                    .lines()
                    .nth(line - 1)
                    .unwrap()
                    .ends_with(&format!("width {width} \\{meta}")));
            }
        }
        let word = build.rtl("rtlil", false, false).unwrap();
        assert!(word.contains(r"connect \WR_CLK \clk_src"));
        assert!(word.contains(&format!(
            r"parameter \WR_CLK_POLARITY 1'{}",
            u8::from(!reverse)
        )));
        assert!(word.contains(r"parameter \RD_CLK_ENABLE 1'0"));
        let gate = build.rtl("gates", false, false).unwrap();
        let kind = if reverse { "$_DFFE_NP_" } else { "$_DFFE_PP_" };
        let cells: Vec<_> = gate
            .split("  cell ")
            .filter(|cell| cell.starts_with(kind))
            .collect();
        assert_eq!(cells.len(), (depth * 8) as usize);
        for cell in cells {
            assert!(cell
                .split_once("  end")
                .unwrap()
                .0
                .contains(r"connect \C \clk_src"));
        }
    }
}

#[test]
fn reusing_a_definition_as_the_top_never_reuses_hidden_ports_or_release_flops() {
    let files = BTreeMap::from([("top".into(), WRAP.into()), ("leaf".into(), EVENT.into())]);
    let mut project = Project::default();
    for top in ["leaf", "top", "leaf", "top"] {
        let build = project.build(&files, top, &Default::default()).unwrap();
        let fresh = Project::default()
            .build(&files, top, &Default::default())
            .unwrap();
        let logical = build.dump();
        let root = top == "leaf";
        for comments in [true, false] {
            let map = mapped(&build, comments);
            assert_eq!(map, fresh.netmap(comments).unwrap());
            let child = &map["definitions"]["EventBridge"];
            for (local, parent) in [("src", "producer"), ("dst", "consumer")] {
                let pin = format!("xumi${local}$reset");
                assert!(logical["definitions"]["EventBridge"]["signals"]
                    .get(&pin)
                    .is_none());
                assert_eq!(child["signals"].get(&pin).is_none(), root);
                if !root {
                    let call = &map["definitions"]["Wrap"]["instances"]["e"];
                    assert_eq!(
                        logical["definitions"]["Wrap"]["instances"]["e"]["domains"][local],
                        parent
                    );
                    assert_eq!(call["pins"]["rst_n"]["references"], json!(["rn"]));
                    assert_eq!(
                        call["pins"][&pin]["references"],
                        json!([format!("xumi${parent}$reset")])
                    );
                    assert_eq!(child["signals"][&pin]["generated"], "synchronized_reset");
                    for target in TARGETS {
                        assert_eq!(call["pins"][&pin][target]["name"], pin);
                        assert_eq!(child["signals"][&pin][target]["name"], pin);
                    }
                }
                for target in TARGETS {
                    let text = build.rtl(target, comments, false).unwrap();
                    assert_eq!(text.contains(&format!("xumi${local}$release")), root);
                    assert_eq!(text.contains(&format!("xumi${parent}$release")), !root);
                }
            }
        }
    }
}

#[test]
fn a_combinational_child_needs_neither_a_release_chain_nor_a_private_pin() {
    let files = BTreeMap::from([
        (
            "a".into(),
            "module A(in c:clock,in r:reset,in d:bit @p,out q:bit @p) {
            domain p=rising(c) reset async_sync high(r)
            sync p { inst b=B(k=c,n=r,i=d) drive q=b.o }
        }"
            .into(),
        ),
        (
            "b".into(),
            "module B(in k:clock,in n:reset,in i:bit @u,out o:bit @u) {
            domain u=rising(k) reset async_sync high(n)
            sync u { drive o=i }
        }"
            .into(),
        ),
    ]);
    let build = Project::default()
        .build(&files, "a", &Default::default())
        .unwrap();
    for target in TARGETS {
        let text = build.rtl(target, false, false).unwrap();
        assert!(!text.contains("$release"));
        assert!(!text.contains("$reset"));
    }
}
