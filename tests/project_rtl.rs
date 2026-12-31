//! Hierarchical output must preserve the connection names and physical widths
//! of the checked instance graph in both supported dialects.
use std::collections::BTreeMap;
use xumi::project::Project;

#[test]
fn origins_follow_instance_calls_across_incremental_edits() {
    let mut files = BTreeMap::from([
        (
            "Pair.xum".into(),
            include_str!("../examples/hierarchy/Pair.xum").into(),
        ),
        (
            "Lane.xum".into(),
            include_str!("../examples/hierarchy/Lane.xum").into(),
        ),
        (
            "Counter.xum".into(),
            include_str!("../examples/counter/next.xum").into(),
        ),
    ]);
    let mut project = Project::default();
    let first = project
        .build(&files, "Pair.xum", &Default::default())
        .unwrap();
    files
        .get_mut("Pair.xum")
        .unwrap()
        .insert_str(0, "// shifted\n");
    let shifted = project
        .build(&files, "Pair.xum", &Default::default())
        .unwrap();
    for target in ["sv", "v"] {
        let annotated = shifted.rtl(target, true, false).unwrap();
        assert_eq!(annotated.matches("module ").count(), 5);
        assert_eq!(annotated.matches("// xumi:Counter.xum:1:8").count(), 2);
        assert!(annotated.contains("module Lane$W$8(  // xumi:Lane.xum:1:8"));
        assert!(annotated.contains("module Pair(  // xumi:Pair.xum:2:8"));
        assert!(annotated.contains("wire [7:0] narrow$data;  // xumi:8:14"));
        assert!(annotated.contains("wire [15:0] wide$data;  // xumi:9:14"));
        for (name, width, en, line) in [("narrow", 8, "en_a", 8), ("wide", 16, "en_b", 9)] {
            let start = format!("Lane$W${width} {name}(");
            let call = annotated.lines().find(|s| s.contains(&start)).unwrap();
            assert!(call.contains(".clk(clk)") && call.contains(".rst(rst)"));
            assert!(call.contains(&format!(".run({en})")));
            assert!(call.contains(&format!(".data({name}$data)")));
            assert!(call.ends_with(&format!("// xumi:{line}:14")));
        }
        let plain = first.rtl(target, false, false).unwrap();
        assert_eq!(plain, shifted.rtl(target, false, false).unwrap());
        let stripped: String = annotated
            .lines()
            .map(|s| format!("{}\n", s.split("  // xumi:").next().unwrap()))
            .collect();
        assert_eq!(stripped, plain);
    }
}

#[test]
fn instance_ports_escape_keywords_and_preserve_nested_wrap_widths() {
    let files = BTreeMap::from([
        (
            "Leaf.xum".into(),
            "module always(in input: uint[9], out output: uint[9]) {
            drive output = input
        }"
            .into(),
        ),
        (
            "Top.xum".into(),
            "module Top(in a: uint[8], out y: uint[9]) {
            inst wire = always(input = (a +% a) +& a)
            let low_bits = slice(wire.output, 7, 0)
            inst cell = always(input = low_bits +& a)
            drive y = cell.output
        }"
            .into(),
        ),
    ]);
    let build = Project::default()
        .build(&files, "Top.xum", &Default::default())
        .unwrap();
    for target in ["sv", "v"] {
        let rtl = build.rtl(target, false, false).unwrap();
        assert_eq!(rtl.matches(r"module \always (").count(), 1);
        assert!(rtl.contains(r"\always  \wire (.\input ("));
        assert!(rtl.contains(r".\output (wire$output)"));
        assert!(rtl.contains("assign y = cell$output;"));
        assert!(
            rtl.find("wire [8:0] wire$output;").unwrap() < rtl.find("(wire$output >> 0)").unwrap()
        );
        if target == "v" {
            assert!(rtl.contains("wire [7:0] wire$input$add = (a + a);"));
            assert!(rtl.contains("wire [8:0] wire$input$add_wide = (wire$input$add + a);"));
            assert!(rtl.contains(r".\input (wire$input$add_wide)"));
            assert!(rtl.contains(r".\input (cell$input$add_wide)"));
        } else {
            assert!(rtl.contains(r".\input (9'(8'(a + a) + a))"));
        }
    }
}

#[test]
fn standalone_emission_must_not_drop_children_or_render_simulator_slots() {
    let files = BTreeMap::from([
        (
            "Leaf.xum".into(),
            "module Leaf(in a: bit, out q: bit) { drive q = a }".into(),
        ),
        (
            "Top.xum".into(),
            "module Top(in x: bit, out y: bit) {
            inst child = Leaf(a = x)
            drive y = child.q
        }"
            .into(),
        ),
    ]);
    let build = Project::default()
        .build(&files, "Top.xum", &Default::default())
        .unwrap();
    let execution = build.simulation_design().unwrap();
    for design in [&build.root().design, &execution] {
        for emit in [xumi::rtl::emit, xumi::rtl::emit_sim] {
            let err = emit(design, "sv", true).unwrap_err();
            assert_eq!(err.code, "E_TARGET");
            assert!(err.message.contains("Build::rtl"));
        }
    }
}
