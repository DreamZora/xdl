//! A first physical witness may be illegal after timing analysis. Read the
//! delivered switches separately from the first proposal and the ranking.
use serde_json::Value;
use std::fmt::Write;
use xumi::fabric::{description, pir::Synthesis, profile::Profile, PinMap};

const MODEL: &str = include_str!("../experiments/stage188/selector.toml");
const SOURCE: &str = "module path(in a:bit, in clk:clock, out q:bit) {
    timing {
        clock clk = period(1000ps)
        input a relative rising(clk) min 0ps max 0ps
        output q relative rising(clk) min 0ps max 0ps
    }
    drive q = a
}";

fn switches(reverse: bool) -> String {
    let mut data = MODEL.to_owned();
    for n in 0..9 {
        let i = if reverse { 8 - n } else { n };
        let claim = [52, 15, 72, 23, 99, 20, 35, 83, 17][i];
        writeln!(
            data,
            r#"
[[switches]]
name = "s{i}"
from = "a"
to = "q"
claims = {{tracks={claim}}}
writes = [{{bit={i},value=true}}]"#
        )
        .unwrap();
    }
    data
}

#[test]
fn the_profile_guides_the_first_route_but_cannot_overrule_real_paths() {
    let pins: PinMap = [
        ("a".into(), "1".into()),
        ("q".into(), "2".into()),
        ("clk".into(), "3".into()),
    ]
    .into();
    let top = xumi::compile_with_timing("path.xum", SOURCE, &Default::default(), &[]).unwrap();
    let view = Synthesis {
        design: &top.design,
        timing: &top.timing,
    };
    for reverse in [false, true] {
        let raw = switches(reverse);
        let desc = description::compile(&raw).unwrap();
        let ordinary = view.run(&desc, &pins, 1, None).unwrap();
        assert!(ordinary.optimization.is_null());
        assert_eq!(ordinary.image, if reverse { [0, 1] } else { [1, 0] });
        for (opt, first) in Profile::ALL.into_iter().zip([5, 8, 1, 3, 6, 0, 2, 7, 4]) {
            let result = view.run(&desc, &pins, 1, Some(opt)).unwrap();
            let info = &result.optimization;
            let work = &info["search_trials"];
            assert_eq!(work["reordered_rows"], 1);
            assert_eq!(work["edge"], 9);
            let key: Value = serde_json::from_str(work["first_checked"].as_str().unwrap()).unwrap();
            assert!(key[2]
                .as_array()
                .unwrap()
                .iter()
                .any(|row| row[1] == serde_json::json!([format!("s{first}")])));
            let rows = info["candidates"].as_array().unwrap();
            assert_eq!(rows.len(), 9);
            assert_eq!(info["layouts_exhaustive"], true);
            let slow = rows.iter().find(|r| r["occupied"]["tracks"] == 15).unwrap();
            assert_eq!(slow["worst_slack_ps"], "-30");
            assert!(slow["score"].is_null());
            if opt == Profile::Area3 {
                assert_eq!(result.image, [0, 1]);
            }
        }
        for (text, bytes) in [
            (
                raw.replace("name = \"s4\"", "name = \"s4\"\ninvert = true"),
                [128, 0],
            ),
            (raw.replace("s4 = [5, 340]", "s4 = {max=340}"), [128, 0]),
            (raw.clone(), [16, 0]),
        ] {
            let desc = description::compile(&text).unwrap();
            let delivered = view.run(&desc, &pins, 1, Some(Profile::Timing3)).unwrap();
            assert_eq!(delivered.image, bytes);
        }
    }
}
