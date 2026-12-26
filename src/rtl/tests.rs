use super::emit;

fn design(source: &str) -> crate::ir::Design {
    crate::compile("test.xdl", source, &Default::default()).unwrap()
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
        assert!(rtl.contains(r"module \always (  // xdl:test.xdl:3:8"));
        assert!(rtl.contains(r"input wire [7:0] \input ,"));
        assert!(rtl.contains(r"assign \output  = "));
        assert!(rtl.contains("// xdl:4:24"));
        let plain = emit(&original, target, false).unwrap();
        assert_eq!(emit(&shifted, target, false).unwrap(), plain);
        let stripped = rtl
            .lines()
            .map(|s| s.split("  // xdl:").next().unwrap())
            .collect::<Vec<_>>()
            .join("\n");
        assert_eq!(stripped + "\n", plain);
    }
}

#[test]
fn falling_edge_and_active_low_reset_do_not_change_dialect() {
    let d = design(include_str!("../../examples/clocks/falling.xdl"));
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
