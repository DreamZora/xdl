use super::emit;

fn design(source: &str) -> crate::ir::Design {
    crate::compile("test.xum", source, &Default::default()).unwrap()
}

#[test]
fn wrap_before_widen_and_number_temporaries_per_destination() {
    let source = "module Sum(in a: uint[8], out y: uint[9]) {
        drive y = ((a +% a) +% a) +& a
    }";
    for input in [
        source.into(),
        source.replace("drive y", "let spare = a +% 1 drive y"),
    ] {
        let d = design(&input);
        let sv = emit(&d, "sv", true).unwrap();
        assert!(sv.contains("9'(8'(8'(a + a) + a) + a)"));
        let v = emit(&d, "v", true).unwrap();
        assert!(!v.contains("'("));
        assert!(v.contains("wire [7:0] y$add = (a + a);"));
        assert!(v.contains("wire [7:0] y$add$2 = (y$add + a);"));
        assert!(v.contains("wire [8:0] y$add_wide = (y$add$2 + a);"));
        assert_eq!(emit(&d, "sv", true).unwrap(), sv);
    }
}

#[test]
fn source_edits_move_comments_without_renaming_keywords() {
    let source = "module always(in input: uint[8], out output: bit) {
        drive output = bit_at(input, 7)
    }";
    let original = design(source);
    let shifted = design(&format!("// first\n// second\n{source}"));
    for target in ["v", "sv"] {
        let rtl = emit(&shifted, target, true).unwrap();
        assert!(rtl.contains(r"module \always (  // xumi:test.xum:3:8"));
        assert!(rtl.contains(r"input wire [7:0] \input ,"));
        assert!(rtl.contains(r"assign \output  = "));
        assert!(rtl.contains("// xumi:4:24"));
        let plain = emit(&original, target, false).unwrap();
        assert_eq!(emit(&shifted, target, false).unwrap(), plain);
        let stripped = rtl
            .lines()
            .map(|s| s.split("  // xumi:").next().unwrap())
            .collect::<Vec<_>>()
            .join("\n");
        assert_eq!(stripped + "\n", plain);
    }
}

#[test]
fn falling_edge_and_active_low_reset_do_not_change_dialect() {
    let d = design(include_str!("../../examples/clocks/falling.xum"));
    for target in ["v", "sv"] {
        let rtl = emit(&d, target, true).unwrap();
        assert!(rtl.contains("always @(negedge clk) begin"));
        assert!(rtl.contains("if (!rst_n) begin"));
        assert!(rtl.contains("sample <= 1'd0;"));
        assert!(rtl.contains("sample <= (enable ? d : sample);"));
    }
}

#[test]
fn negation_cannot_be_parsed_as_the_width_of_a_cast() {
    let d = design("module T(in a:uint[2],out q:bit){drive q = !bit_at(a,0)}");
    let rtl = emit(&d, "sv", true).unwrap();
    assert!(rtl.contains("(!(1'(a >> 0)))"), "{rtl}");
}

#[test]
fn concat_preserves_mux_and_mask_widths_after_slicing() {
    let d = design(
        "module T(in a:uint[16], in s:bit, out y:uint[16]){
            drive y = cat(s ? slice(a,15,8) : 0, slice(a,7,0) & 127)
        }",
    );
    let sv = emit(&d, "sv", false).unwrap();
    assert!(
        sv.contains("{8'(s ? 8'(a >> 8) : 8'd0), 8'(8'(a >> 0) & 8'd127)}"),
        "{sv}"
    );
    assert!(!emit(&d, "v", false).unwrap().contains("'("));
}

#[test]
fn masked_forwarding_reuses_the_only_array_read() {
    let source = include_str!("../../examples/storage/ram.xum")
        .replace("rising(clk) reset high(rst)", "falling(clk) reset low(rst)")
        .replace("read_old", "read_new")
        .replace("cells, raddr", "cells, raddr +% 1")
        .replace("waddr, wdata", "waddr, wdata -% 1");
    let d = design(&source);
    for target in ["v", "sv"] {
        let rtl = emit(&d, target, true).unwrap();
        assert!(rtl.contains("reg [7:0] cells [0:4];  // xumi:9:13"));
        assert!(!rtl.contains("initial"));
        assert_eq!(rtl.matches("always @(negedge clk)").count(), 2);
        assert!(rtl.contains("rst && xumi$cells$ram$we && (xumi$cells$ram$wa < 3'd5)"));
        assert_eq!(rtl.matches("cells[").count(), 2); // one read plus one bit write
        if cfg!(feature = "experimental-ram-forwarding") {
            assert!(rtl.contains("if (!rst) begin"));
            assert!(rtl.contains("wire [7:0] result;"));
            let prefix = "xumi$cells$ram$";
            let (clear, load) = rtl
                .split_once("end else if (xumi$cells$ram$re) begin")
                .unwrap();
            for (reg, width, source) in [
                ("old_q", 8, "word"),
                (
                    "hit_q",
                    1,
                    "write && xumi$cells$ram$ra == xumi$cells$ram$wa",
                ),
                ("data_q", 8, "data"),
                ("mask_q", 8, "mask"),
            ] {
                assert!(clear.contains(&format!("{prefix}{reg} <= {width}'d0;")));
                assert!(load.contains(&format!("{prefix}{reg} <= {prefix}{source};")));
            }
            assert!(rtl.contains("assign result = xumi$cells$ram$hit_q ?"));
            assert!(rtl.contains("xumi$cells$ram$old_q & ~xumi$cells$ram$mask_q"));
        } else {
            assert!(rtl.contains("if (!rst) result <= 8'd0;"));
            assert!(rtl.contains("xumi$cells$ram$word & ~xumi$cells$ram$mask"));
        }
        if target == "v" {
            assert!(rtl.contains("wire [2:0] cells$ra$add = (raddr + 3'd1);"));
            assert!(rtl.contains("wire [7:0] cells$wdata$sub = (wdata - 8'd1);"));
        }
    }
}

#[test]
fn only_masked_new_data_uses_registered_bypass() {
    let template = "module Tiny(in clk: clock, in bit_d: uint[1] @core, out q: uint[1] @core) {
        domain core = rising(clk) reset none
        sync core {
            ram cells: uint[1] depth 1
            port output = read_new(cells,0,1)
            write cells(0,bit_d,1,bit_d)
            drive q = output
        }
    }";
    for (text, eligible) in [
        (template.to_owned(), true),
        (template.replace("read_new", "read_old"), false),
        (
            template.replace("read_new(cells,0,1)", "read_now(cells,0)"),
            false,
        ),
        (template.replace(",1,bit_d)", ",1)"), false),
    ] {
        let d = design(&text);
        for fmt in ["sv", "v", "rtlil", "gates"] {
            let out = emit(&d, fmt, false).unwrap();
            let forward = eligible
                && matches!(fmt, "sv" | "v")
                && cfg!(feature = "experimental-ram-forwarding");
            assert_eq!(out.contains("xumi$cells$ram$hit_q"), forward);
            if forward {
                assert!(out.contains(r"assign \output  = xumi$cells$ram$hit_q"));
                assert!(out.contains("if (xumi$cells$ram$re) begin"));
                assert!(!out.contains("initial") && !out.contains("hit_q <= 1'd0;"));
            }
        }
    }
}

#[test]
fn initialized_rom_is_self_contained_and_escapes_keywords() {
    let source = "module T(in clk: clock, in a: uint[1] @core, out q: uint[8] @core) {
        domain core = rising(clk) reset none
        sync core {
            rom table: uint[8] depth 2 init image
            port output = read_now(table, a)
            drive q = output
        }
    }";
    let build = crate::project::Project::default()
        .build_with_images(
            &[("T.xum".into(), source.into())].into(),
            "T.xum",
            &Default::default(),
            &[],
            &[("image".into(), "0a\nff\n".into())].into(),
        )
        .unwrap();
    for target in ["v", "sv"] {
        let rtl = build.rtl(target, false, false).unwrap();
        assert!(rtl.contains(r"reg [7:0] \table  [0:1];"));
        assert!(rtl.contains(r"\table [0] = 8'ha;"));
        assert!(rtl.contains(r"\table [1] = 8'hff;"));
        assert!(rtl.contains(r"xumi$table$rom$word = \table [xumi$table$rom$ra];"));
        assert!(rtl.contains(r"assign \output  = xumi$table$rom$word;"));
        assert!(!rtl.contains("always") && !rtl.contains("$readmem"));
    }
}

// Count real backend entries rather than inferring reuse from equal output.
// Thread-local because unrelated Rust tests render in parallel.
thread_local! {
    static RENDERS: std::cell::Cell<[usize; 4]> = const { std::cell::Cell::new([0; 4]) };
}

pub(crate) fn rendered(target: &str) {
    let mut counts = RENDERS.get();
    counts[match target {
        "sv" => 0,
        "v" => 1,
        "rtlil" => 2,
        "gates" => 3,
        _ => unreachable!(),
    }] += 1;
    RENDERS.set(counts);
}

#[test]
fn maps_do_not_retain_unrequested_rom_initializers() {
    use crate::project::Project;
    use std::collections::BTreeMap;
    let sources = BTreeMap::from([(
        "rom.xum".into(),
        include_str!("../../examples/storage/rom.xum").into(),
    )]);
    let images = BTreeMap::from([("CODE".into(), "00\nff\n2a\n".into())]);
    let build = Project::default()
        .build_with_images(&sources, "rom.xum", &Default::default(), &[], &images)
        .unwrap();
    for (target, comments) in [("map", true), ("netmap", false)] {
        let batch = build.mapped_rtl(comments, &[target.into()]).unwrap();
        if target == "netmap" {
            assert!(batch.into_netmap().unwrap().1.is_empty());
        } else {
            assert!(batch.into_parts().1.is_empty());
        }
        RENDERS.set([0; 4]);
        // Both ordinary outputs must still be cold after requesting only
        // metadata. Counting actual renders avoids a platform-specific RSS limit.
        for t in ["sv", "v"] {
            let text = build.rtl(t, comments, false).unwrap();
            assert!(text.contains("initial begin"));
        }
        assert_eq!(RENDERS.take(), [1, 1, 0, 0]);
    }
}

#[test]
fn mapped_delivery_counts_real_renders_and_rebases_cached_locations() {
    use crate::project::Project;
    use std::collections::BTreeMap;
    let mut sources = BTreeMap::from([
        (
            "a.xum".into(),
            "module A(in d:bit,out q:bit) { drive q=d }".into(),
        ),
        (
            "b.xum".into(),
            "module B(in d:bit,out q:bit) { drive q=!d }".into(),
        ),
        (
            "top.xum".into(),
            "module Top(in d:bit,out q:bit) { inst a=A(d=d) inst b=B(d=a.q) drive q=b.q }".into(),
        ),
    ]);
    let mut project = Project::default();
    let build = project
        .build(&sources, "top.xum", &Default::default())
        .unwrap();
    assert_eq!(build.order, ["A", "B", "Top"]);
    RENDERS.set([0; 4]);
    let (text, dual) = build.rtl_with_dual_map("v", true, false).unwrap();
    assert_eq!(RENDERS.take(), [3, 3, 0, 0]);
    let (single, sidecar) = build.rtl_with_map("v", true, false).unwrap();
    assert_eq!(RENDERS.take(), [0, 3, 0, 0]);
    assert_eq!(single, text);
    assert_eq!(sidecar["outputs"]["v"], dual["outputs"]["v"]);
    let want = ["v", "map", "netmap", "gates", "rtlil", "sv"].map(String::from);
    let batch = build.mapped_rtl(true, &want).unwrap();
    assert_eq!(batch.encoded_map().unwrap().get(), dual.to_string());
    let (raw, texts) = batch.into_netmap().unwrap();
    assert_eq!(RENDERS.take(), [3; 4]);
    assert_eq!(texts["v"], text);
    let saved = crate::SavedMap::parse(raw.get()).unwrap();
    let all = saved
        .verify_with_outputs(&build, true, false, &["sv", "v", "gates", "rtlil"])
        .unwrap();
    assert_eq!(RENDERS.take(), [3; 4]);
    assert_eq!(all, texts);
    let pair = ["sv", "v", "map"].map(String::from);
    let hot = build.mapped_rtl(true, &pair).unwrap().into_parts();
    assert_eq!(RENDERS.take(), [0; 4]);
    assert_eq!(hot.0, dual);
    assert_eq!(build.rtl("v", true, false).unwrap(), text);
    assert_eq!(RENDERS.take(), [0; 4]);

    // B stays reusable but moves down the file when A gains a declaration.
    sources.insert(
        "a.xum".into(),
        "module A(in d:bit,out q:bit) { let tmp=d drive q=tmp }".into(),
    );
    let edited = project
        .build(&sources, "top.xum", &Default::default())
        .unwrap();
    assert_eq!(edited.reused, ["B"]);
    let (actual, next) = edited.mapped_rtl(true, &pair).unwrap().into_parts();
    assert_eq!(RENDERS.take(), [2, 2, 0, 0]);
    assert_ne!(
        actual["definitions"]["B"]["v"]["line"],
        dual["definitions"]["B"]["v"]["line"]
    );
    let clean = Project::default()
        .build(&sources, "top.xum", &Default::default())
        .unwrap();
    assert_eq!(actual, clean.rtl_map(true, false).unwrap());
    for target in ["sv", "v"] {
        assert_eq!(next[target], clean.rtl(target, true, false).unwrap());
    }
}
