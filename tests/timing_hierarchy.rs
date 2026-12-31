//! Instances share a compiled specialization. Clock requirements are checked at
//! each instance, after following its actual control connections to the top.
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::project::{Build, Project};

const PAIR: &str = include_str!("../examples/hierarchy/Pair.xum");
const LANE: &str = include_str!("../examples/hierarchy/Lane.xum");
const COUNTER: &str = include_str!("../examples/counter/next.xum");
const BOARD: (&str, &str) = ("board.xumt", "timing for Pair {\n    clock clk = 20ns\n}");

type Files = BTreeMap<String, String>;

fn pair() -> Files {
    Files::from([
        ("top.xum".into(), PAIR.into()),
        ("lane.xum".into(), LANE.into()),
        ("leaf.xum".into(), COUNTER.into()),
    ])
}

fn check(p: &mut Project, src: &Files, files: &[(&str, &str)]) -> xumi::Result<Build> {
    p.build_with_timing(src, "top.xum", &Default::default(), files)
}

fn binding<'a>(report: &'a Value, path: &str) -> &'a Value {
    report["clock_bindings"]
        .as_array()
        .unwrap()
        .iter()
        .find(|b| b["instance"] == path)
        .unwrap_or_else(|| panic!("missing binding for {path} in {report}"))
}

#[test]
fn shared_definition_has_distinct_bindings_and_no_stale_file_selection() {
    let mut src = pair();
    src.insert("top.xum".into(), PAIR.replace("2 * W", "W"));
    let mut p = Project::default();
    let all = ("all.xumt", "timing for Counter { clock clk = 50MHz }");
    let one = (
        "one.xumt",
        "timing for Pair.wide.counter {\n    clock clk = 20ns\n}",
    );
    let selected = check(&mut p, &src, &[one, BOARD, all, one]).unwrap();
    let report = selected.timing_json();
    assert_eq!(report["clocks"].as_array().unwrap().len(), 1);
    assert_eq!(report["clocks"][0]["sources"].as_array().unwrap().len(), 1);
    assert_eq!(report["clock_bindings"].as_array().unwrap().len(), 4);
    let narrow = binding(&report, "Pair.narrow.counter");
    let wide = binding(&report, "Pair.wide.counter");
    assert_eq!(narrow["definition"], "Counter$W$8");
    assert_eq!(wide["definition"], narrow["definition"]);
    assert_eq!(wide["call"]["file"], "lane.xum");
    assert_eq!(wide["call"]["line"], 5);
    assert_eq!(wide["file"], "leaf.xum");
    assert_eq!(wide["declared_at"]["line"], 2);
    assert_eq!(narrow["sources"].as_array().unwrap().len(), 1);
    assert_eq!(narrow["sources"][0]["file"], "all.xumt");
    assert_eq!(wide["sources"].as_array().unwrap().len(), 2);
    assert_eq!(wide["sources"][0], narrow["sources"][0]);
    assert_eq!(wide["sources"][1]["file"], "one.xumt");
    let fresh = check(&mut Project::default(), &src, &[all, one, BOARD]).unwrap();
    assert_eq!(report, fresh.timing_json());

    let same = check(&mut p, &src, &[all, one, BOARD]).unwrap();
    assert!(!same.timing_rebound);
    let bad = one.1.replace("20ns", "10ns");
    let err = check(&mut p, &src, &[BOARD, (one.0, &bad)]).unwrap_err();
    assert_eq!(err.code, "E_TIMING_CONFLICT");
    assert_eq!(err.source.as_deref(), Some(one.0));
    assert_eq!((err.at.line, err.at.column), (2, 5));
    for part in [
        "Pair.wide.counter",
        "lane.xum:5:14",
        "board.xumt:2:5",
        "20ns",
        "10ns",
    ] {
        assert!(err.message.contains(part), "{err:?}");
    }

    let removed = check(&mut p, &src, &[BOARD, all]).unwrap();
    assert!(removed.timing_rebound);
    assert!(removed.rebuilt.is_empty());
    assert_eq!(removed.dump(), selected.dump());
    let now = removed.timing_json();
    assert_eq!(
        binding(&now, "Pair.wide.counter")["sources"],
        narrow["sources"]
    );
    assert_eq!(selected.timing_json(), report);
}

#[test]
fn child_declarations_never_create_a_primary_clock() {
    let mut src = pair();
    let mut p = Project::default();
    let plain = check(&mut p, &src, &[]).unwrap().timing_json();
    assert_eq!(plain["clocks"], json!([]));
    assert_eq!(plain["clock_bindings"], json!([]));
    assert_eq!(plain["unconstrained_clocks"], json!(["clk"]));
    for leaf in [
        COUNTER.replace(": clock", ": clock @period(20ns)"),
        COUNTER.replace("sync rising", "timing clock clk = 50MHz\n    sync rising"),
        COUNTER.replace(
            "sync rising",
            "timing require hz(50000000) == frequency(clk)\n    sync rising",
        ),
    ] {
        src.insert("leaf.xum".into(), leaf);
        let bound = check(&mut p, &src, &[BOARD]).unwrap().timing_json();
        assert_eq!(bound["requirements"], json!([]));
        let err = check(&mut p, &src, &[]).unwrap_err();
        assert_eq!(err.code, "E_TIMING_TARGET", "{err:?}");
        assert_eq!(err.source.as_deref(), Some("leaf.xum"));
        assert!(err.message.contains("Pair.narrow.counter"), "{err:?}");
    }
}

#[test]
fn renamed_pins_inherit_the_waveform_unless_explicitly_checked() {
    let src = Files::from([
        (
            "top.xum".into(),
            PAIR.replace("clk", "osc")
                .replace("osc = osc", "lane_clk = osc"),
        ),
        (
            "lane.xum".into(),
            LANE.replace("clk", "lane_clk")
                .replace("lane_clk = lane_clk", "core_clk = lane_clk")
                .replace(": clock", ": clock @period(20ns)"),
        ),
        (
            "leaf.xum".into(),
            COUNTER.replace("clk", "core_clk").replace(
                "sync rising",
                "timing clock core_clk = 50MHz\n    sync rising",
            ),
        ),
    ]);
    let board = (
        "board.xumt",
        "timing for Pair { clock osc = period(20ns, rise=2ns, fall=8ns) }",
    );
    let wave = "timing for Pair.wide.counter { clock core_clk = period(20ns, rise=2ns, fall=8ns) }";
    let mut p = Project::default();
    let report = check(&mut p, &src, &[board, ("leaf.xumt", wave)])
        .unwrap()
        .timing_json();
    assert_eq!(report["clocks"][0]["rise_ns"], "2");
    assert_eq!(report["clocks"][0]["fall_ns"], "8");
    for (path, pin, kind) in [
        ("Pair.narrow", "lane_clk", "attribute"),
        ("Pair.narrow.counter", "core_clk", "module"),
    ] {
        let b = binding(&report, path);
        assert_eq!(b["port"], pin);
        assert_eq!(b["root_port"], "osc");
        assert_eq!(b["sources"][0]["kind"], kind);
        assert_eq!(b["sources"][0]["explicit_waveform"], false);
    }
    let checked = &binding(&report, "Pair.wide.counter")["sources"][1];
    assert_eq!(checked["explicit_waveform"], true);
    assert_eq!(checked["rise_ns"], "2");
    assert_eq!(checked["fall_ns"], "8");
    for bad in [wave.replace("2ns", "1ns"), wave.replace("8ns", "9ns")] {
        let err = check(&mut p, &src, &[board, ("leaf.xumt", &bad)]).unwrap_err();
        assert_eq!(err.code, "E_TIMING_CONFLICT", "{err:?}");
        assert!(err.message.contains("Pair.wide.counter"), "{err:?}");
    }
}

#[test]
fn module_constraints_evaluate_constants_per_specialization() {
    let mut src = pair();
    src.insert(
        "lane.xum".into(),
        LANE.replace("sync rising", "const HZ = W * 6_250_000\n    sync rising"),
    );
    let mut p = Project::default();
    for clause in ["require hz(HZ) == frequency(clk)", "clock clk = hz(HZ)"] {
        let text = format!("timing for Lane {{ {clause} }}");
        let narrow = text.replace("Lane", "Pair.narrow");
        let report = check(&mut p, &src, &[BOARD, ("lane.xumt", &narrow)])
            .unwrap()
            .timing_json();
        let source = &binding(&report, "Pair.narrow")["sources"][0];
        assert_eq!(source["operand"], "HZ");
        assert_eq!(source["defined_at"]["line"], 4);
        assert_eq!(source["expected_hz"], "50000000");
        let err = check(&mut p, &src, &[BOARD, ("lane.xumt", &text)]).unwrap_err();
        assert_eq!(err.code, "E_TIMING_CONFLICT", "{err:?}");
        for part in [
            "Pair.wide",
            "top.xum:8:14",
            "100000000Hz",
            "50000000Hz",
            "defined at lane.xum:4:",
        ] {
            assert!(err.message.contains(part), "{err:?}");
        }
    }
}

#[test]
fn changing_top_parameters_rechecks_even_an_unchanged_instance_file() {
    let mut src = pair();
    src.insert(
        "top.xum".into(),
        PAIR.replace("sync rising", "timing clock clk = 16Hz\n    sync rising"),
    );
    let files = [(
        "leaf.xumt",
        "timing for Pair.wide.counter { require hz(W) == frequency(clk) }",
    )];
    let mut p = Project::default();
    // Top W=8, actual child W=16, child default W=4.
    let report = check(&mut p, &src, &files).unwrap().timing_json();
    let source = &binding(&report, "Pair.wide.counter")["sources"][0];
    assert_eq!(source["operand"], "W");
    assert_eq!(source["expected_hz"], "16");
    assert_eq!(source["defined_at"]["line"], 1);
    let params = BTreeMap::from([("W".into(), 4u32.into())]);
    let fail = |project: &mut Project| {
        project
            .build_with_timing(&src, "top.xum", &params, &files)
            .unwrap_err()
    };
    let warm = fail(&mut p);
    let cold = fail(&mut Project::default());
    assert_eq!(warm.code, "E_TIMING_CONFLICT", "{warm:?}");
    assert_eq!(warm.source.as_deref(), Some("leaf.xumt"));
    assert_eq!(warm.message, cold.message);
    assert_eq!(warm.at, cold.at);
    for part in ["Pair.wide.counter", "16Hz", "8Hz"] {
        assert!(warm.message.contains(part), "{warm:?}");
    }
    assert!(!check(&mut p, &src, &files).unwrap().timing_rebound);
}

#[test]
fn only_reachable_scopes_and_clock_input_pins_match() {
    let mut src = pair();
    src.insert("unused.xum".into(), COUNTER.replace("Counter", "Unused"));
    for clause in [
        "Unused { clock clk = 20ns }",
        "Pair.typo.counter { clock clk = 20ns }",
        "Lane.counter { clock clk = 20ns }",
        "Pair.wide.counter { clock enable = 20ns }",
        "Pair.wide { require hz(50000000) == frequency(missing) }",
    ] {
        let text = format!("timing for {clause}");
        let err = check(&mut Project::default(), &src, &[BOARD, ("bad.xumt", &text)]).unwrap_err();
        assert_eq!(err.code, "E_TIMING_TARGET", "{clause}: {err:?}");
        assert_eq!(err.source.as_deref(), Some("bad.xumt"));
    }
    let io = (
        "lane.xumt",
        "timing for Pair.narrow { input run relative rising(clk) min 0ns max 1ns }",
    );
    let err = check(&mut Project::default(), &src, &[BOARD, io]).unwrap_err();
    assert_eq!(err.code, "E_TIMING_UNSUPPORTED", "{err:?}");
}

#[test]
fn single_module_project_reports_the_same_top_level_constraints() {
    let blink = include_str!("../examples/timing/Blink.xum");
    let files = [(
        "board.xumt",
        include_str!("../examples/timing/board50.xumt"),
    )];
    let src = Files::from([("top.xum".into(), blink.into())]);
    let flat = xumi::compile_with_timing("top.xum", blink, &Default::default(), &files).unwrap();
    let build = check(&mut Project::default(), &src, &files).unwrap();
    let report = build.timing_json();
    assert_eq!(report, flat.timing_json());
    assert_eq!(report["format"], "xumi-timing-v1");
    assert_eq!(report["clock_bindings"], json!([]));
    assert_eq!(report["requirements"][0]["expected_hz"], "50000000");
    assert_eq!(report["clocks"][0]["sources"].as_array().unwrap().len(), 3);
    assert_eq!(report["unconstrained_io"], json!(["rst", "led"]));
}

#[test]
fn repeated_constraints_are_bounded_across_instances_and_do_not_poison_the_cache() {
    // A small DAG with 512 leaf instances and 129 checks per leaf.
    let mut src = pair();
    let mut child = "Lane".to_string();
    for depth in 0..9 {
        let name = format!("Branch{depth}");
        let parent = format!(
            "module {name}[W: pos = 4](
    in clk: clock, in rst: reset, in run: bit, out data: uint[W]
) {{
    sync rising(clk) reset high(rst) {{
        inst first = {child}[W = W](clk = clk, rst = rst, run = run)
        inst second = {child}[W = W](clk = clk, rst = rst, run = run)
        drive data = first.data ^ second.data
    }}
}}"
        );
        let file = if depth == 8 {
            "top.xum".into()
        } else {
            format!("{name}.xum")
        };
        src.insert(file, parent);
        child = name;
    }
    let board = ("top.xumt", "timing for Branch8 { clock clk = 20ns }");
    let many = format!("timing for Lane {{\n{}}}", "clock clk = 20ns\n".repeat(129));
    let mut project = Project::default();
    check(&mut project, &src, &[board]).unwrap();
    let error = check(&mut project, &src, &[board, ("many.xumt", &many)]).unwrap_err();
    assert_eq!(error.code, "E_LIMIT", "{error:?}");
    assert_eq!(error.source.as_deref(), Some("many.xumt"));
    assert!(error.message.contains("65536 child constraints"));
    assert!(!check(&mut project, &src, &[board]).unwrap().timing_rebound);
}
