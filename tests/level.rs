use std::collections::BTreeMap;
use xumi::{compile, dump, rtl};

const LEVEL: &str = include_str!("../examples/clocks/level.xum");

#[test]
fn domains_preserve_edges_and_two_stage_release_in_either_order() {
    let (head, rest) = LEVEL.split_once("    sync src").unwrap();
    let (src, dst) = rest.split_once("    sync dst").unwrap();
    let reverse = format!(
        "{head}    sync dst{}    sync src{src}}}",
        dst.trim_end().strip_suffix('}').unwrap()
    );
    for text in [LEVEL, &reverse] {
        let d = compile("level", text, &BTreeMap::new()).unwrap();
        let ir = dump(&d);
        assert_eq!(ir["domains"]["src"]["edge"], "rising");
        assert_eq!(ir["domains"]["dst"]["edge"], "falling");
        let reset = &ir["domains"]["dst"]["reset"];
        assert_eq!(reset["mode"], "async_sync");
        assert_eq!(reset["release_stages"], 2);
        assert_eq!(reset["active_high"], false);
        for (stage, source) in [
            ("xumi$sampled$meta", "held"),
            ("sampled", "xumi$sampled$meta"),
        ] {
            let s = &ir["signals"][stage];
            assert_eq!(s["domain"], "dst");
            assert_eq!(
                ir["nodes"][s["next"].as_u64().unwrap() as usize]["signal"],
                source
            );
        }
        for target in ["v", "sv"] {
            let rtl = rtl::emit(&d, target, true).unwrap();
            assert_eq!(rtl.matches(r#"(* ASYNC_REG = "TRUE" *)"#).count(), 3);
            assert!(rtl.contains("always @(posedge clk_src) begin"));
            assert!(rtl.contains("always @(negedge clk_dst or negedge rst_dst_n) begin"));
            assert!(rtl.contains("xumi$dst$release <= {xumi$dst$release[0], 1'b0};"));
            assert!(rtl.contains("wire xumi$dst$reset = xumi$dst$release[1];"));
            assert!(rtl.contains("always @(negedge clk_dst or posedge xumi$dst$reset) begin"));
            assert!(rtl.contains("xumi$sampled$meta <= held;  // xumi:"));
            assert!(rtl.contains("sampled <= xumi$sampled$meta;  // xumi:"));
            assert!(rtl.contains("assign seen_out = sampled;"));
        }
    }
}

#[test]
fn reject_cross_domain_reads_writes_and_incompatible_resets() {
    for (from, to, code) in [
        ("seen_out = sampled", "seen_out = held", "E_CDC"),
        ("seen_out = sampled", "seen_out = !held", "E_CDC"),
        (
            "seen_out = sampled",
            "seen_out = bit_at(cat(sampled,held), 0)",
            "E_CDC",
        ),
        ("sampled = held", "sampled = data_in", "E_CDC"),
        (
            "sampled = held",
            "sampled = held sync_level alias = held",
            "E_CDC",
        ),
        ("seen_out = sampled", "held_out = sampled", "E_CDC"),
        ("sync dst", "sync src", "E_DOMAIN"),
        ("bit @dst", "bit @typo", "E_DOMAIN"),
        ("bit @src", "bit", "E_DOMAIN"),
        ("async_sync low(rst_dst_n)", "sync high(rst_src)", "E_RESET"),
    ] {
        let err = compile("level", &LEVEL.replace(from, to), &BTreeMap::new()).unwrap_err();
        assert_eq!(err.code, code, "{to} {err:?}");
    }
}
