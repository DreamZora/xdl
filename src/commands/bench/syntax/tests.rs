use super::*;

#[test]
fn elastic_script_and_explicit_plan_have_identical_inputs() {
    let test = include_str!("../../../../experiments/stage178/syntax/elastic.xumb");
    let plan = include_str!("../../../../experiments/stage178/syntax/elastic.toml");
    assert_eq!(parse(test).unwrap(), plan.parse::<Table>().unwrap());
}

#[test]
fn concurrent_clocks_and_feedback_keep_wide_values_and_edge_names() {
    let test = "
        clock a period 2 high 1
        clock b period 7 high 2 first 3
        phase 4 { drive rst = 1 drive input = 0 }
        phase 10_000 {
            stop a
            drive rst = 0
            drive input = prev.done == 1 & prev.rst == 0 ? prev.q : range(0, 340282366920938463463374607431768211456)
            on falling(b)
            until after.done == 1
        }
        score transfer {
            order id
            accept (in.input) on rising(a) when in.rst == 0
            deliver (before.q) on falling(b) when before.done == 1
        }
    ";
    let plan = parse(test).unwrap();
    assert_eq!(plan["seed"].as_integer(), Some(0));
    assert_eq!(plan["trace"].as_bool(), Some(false));
    assert_eq!(plan["clock"]["b"]["first"].as_integer(), Some(3));
    let phase = &plan["phase"][1];
    assert_eq!(phase["ticks"].as_integer(), Some(10_000));
    assert_eq!(phase["stop"][0].as_str(), Some("a"));
    assert_eq!(phase["on"].as_str(), Some("falling(b)"));
    assert_eq!(phase["until"]["after.done"].as_integer(), Some(1));
    let call = &phase["drive"]["input"];
    assert_eq!(call["when"]["prev.rst"].as_integer(), Some(0));
    assert_eq!(call["then"].as_str(), Some("prev.q"));
    assert_eq!(
        call["else"]["range"][1].as_str(),
        Some("340282366920938463463374607431768211456")
    );
    let score = &plan["score"][0];
    assert_eq!(score["order"].as_str(), Some("id"));
    assert_eq!(score["accept_on"].as_str(), Some("rising(a)"));
    assert_eq!(score["deliver_on"].as_str(), Some("falling(b)"));
}

#[test]
fn duplicate_or_ambiguous_statements_fail_at_their_origin() {
    for (source, point) in [
        (
            "// first\nphase 3 { drive d = 0\n  drive d = 1 }",
            "3:3: duplicate d",
        ),
        ("seed 6\nseed 7", "2:1: duplicate seed"),
        (
            "phase 1 { expect after.x == 0\nexpect after.x == 1 }",
            "2:8: duplicate after.x",
        ),
        (
            "clock a period 4 high 1\nclock a period 5 high 2",
            "2:1: duplicate a",
        ),
        ("phase 5 { stop a\nstop a }", "2:1: duplicate stop a"),
        (
            "phase 2 { drive d = after.x }",
            "1:21: drive feedback requires prev.PIN",
        ),
        ("phase 1__2 {}", "1:7: expected an unsigned decimal integer"),
        ("phase 9 {\n", "2:1: unexpected end"),
        ("// 说明\u{2028}phase 2 {}", "1:6: ambiguous line break"),
    ] {
        let error = parse(source).unwrap_err();
        assert!(error.starts_with(point), "{error}");
    }
}

#[test]
fn deep_feedback_is_limited_before_binding() {
    let text = format!(
        "phase 2 {{ drive a = {}0 }}",
        "prev.y == 1 ? choose(1, 2) : ".repeat(17)
    );
    assert!(parse(&text)
        .unwrap_err()
        .contains("drive nesting exceeds 16"));
}
