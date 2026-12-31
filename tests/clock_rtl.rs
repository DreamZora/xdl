use xumi::{compile, ir::Design, rtl};

fn design(src: &str) -> Design {
    compile("clock.xum", src, &Default::default()).unwrap()
}

#[test]
fn simultaneous_updates_of_one_register_on_both_edges_require_simulation() {
    let d = design(include_str!("../examples/clocks/both.xum"));
    for target in ["v", "sv"] {
        let error = rtl::emit(&d, target, true).unwrap_err();
        assert_eq!((error.code, error.at.line), ("E_TARGET", 4));
        assert!(error.message.contains("--sim-rtl"));
        let rtl = rtl::emit_sim(&d, target, true).unwrap();
        assert_eq!(rtl.matches("always @").count(), 1);
        assert!(rtl.contains("always @(posedge clk or negedge clk) begin  // xumi:4:10"));
    }
}

#[test]
fn unreset_states_have_one_driver_each_and_no_initial_value() {
    let d = design(include_str!("../examples/clocks/phases.xum"));
    for target in ["v", "sv"] {
        let rtl = rtl::emit(&d, target, false).unwrap();
        assert_eq!(rtl.matches("always @").count(), 2);
        assert!(rtl.contains("always @(posedge clk) begin\n        first <= a;\n    end"));
        assert!(rtl.contains("always @(negedge clk) begin\n        second <= b;\n    end"));
        assert!(!rtl.contains("initial"));
    }
}

#[test]
fn transparent_outputs_are_procedural_and_hold_without_an_else() {
    for (src, gate) in [
        (include_str!("../examples/clocks/high.xum"), "gate"),
        (include_str!("../examples/clocks/low.xum"), "!gate"),
    ] {
        let d = design(src);
        for target in ["v", "sv"] {
            let rtl = rtl::emit(&d, target, true).unwrap();
            assert!(rtl.contains("output reg q"));
            assert!(rtl.contains("always @* begin  // xumi:2:"));
            assert!(rtl.contains(&format!("if ({gate}) begin")));
            assert!(rtl.contains("q <= d;  // xumi:3:20"));
            assert!(!rtl.contains("else"));
            assert!(!rtl.contains("assign q"));
        }
    }
}

#[test]
fn direct_async_reset_uses_external_polarity_and_escaped_ports() {
    for (polarity, edge, invert) in [("high", "posedge", ""), ("low", "negedge", "!")] {
        let d = design(&format!(
            "module Capture(in logic: clock, in wire: reset, in a: bit @sys, out y: bit @sys) {{
                domain sys = falling(logic) reset async {polarity}(wire)
                sync sys {{ reg q: bit = 1 next q = a drive y = q }}
            }}"
        ));
        for target in ["v", "sv"] {
            let rtl = rtl::emit(&d, target, false).unwrap();
            assert!(rtl.contains(&format!(r"always @(negedge \logic  or {edge} \wire )")));
            assert!(rtl.contains(&format!(r"if ({invert}\wire ) begin")));
            assert!(rtl.contains("q <= 1'd1;"));
            assert!(!rtl.contains("$release"));
        }
    }
}

#[test]
fn unreset_synchronizer_has_no_synthetic_reset() {
    let d = design(
        "module Pin(in clk: clock, in input: bit @async, out y: bit @sys) {
        domain sys = rising(clk) reset none
        sync sys { sync_level logic = input drive y = logic }
    }",
    );
    for target in ["v", "sv"] {
        let rtl = rtl::emit(&d, target, false).unwrap();
        assert_eq!(rtl.matches("ASYNC_REG").count(), 2);
        assert!(rtl.contains(r"xumi$logic$meta <= \input ;"));
        assert!(rtl.contains(r"\logic  <= xumi$logic$meta;"));
        assert!(!rtl.contains("if ("));
    }
}

#[test]
fn shared_reset_releases_independently_and_source_comments_are_optional() {
    let src = "module Pair(in clk: clock, in rst: reset, in a: bit @p, out y: bit @n) {
        domain p = rising(clk) reset async_sync high(rst)
        domain n = falling(clk) reset async_sync high(rst)
        sync p { reg q: bit = 0 next q = a }
        sync n { sync_level seen = q drive y = seen }
    }";
    let d = design(src);
    let moved = design(&format!("\n{src}"));
    for target in ["v", "sv"] {
        let plain = rtl::emit(&d, target, false).unwrap();
        assert_eq!(plain, rtl::emit(&moved, target, false).unwrap());
        for (name, edge) in [("p", "posedge"), ("n", "negedge")] {
            assert!(plain.contains(&format!("always @({edge} clk or posedge rst)")));
            assert!(plain.contains(&format!("if (rst) xumi${name}$release <= 2'b11;")));
            assert!(plain.contains(&format!(
                "always @({edge} clk or posedge xumi${name}$reset)"
            )));
        }
        let rtl = rtl::emit(&d, target, true).unwrap();
        let stripped: String = rtl
            .lines()
            .map(|line| format!("{}\n", line.split("  // xumi:").next().unwrap()))
            .collect();
        assert_eq!(plain, stripped);
    }
}
