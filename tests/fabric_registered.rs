//! Decode the packed address pins without calling the synthesis evaluator.
use xumi::fabric::{synth::alternatives, Circuit, Device, Site};

fn device(registered: &[usize]) -> Device {
    let mut sites: Vec<_> = ["clock", "input", "output", "dff", "truth:0000000100011111"]
        .into_iter()
        .map(|kind| Site {
            name: kind.into(),
            kind: kind.into(),
            ..Site::default()
        })
        .collect();
    for (kind, arities) in [("lut", &[4; 5][..]), ("registered_table", registered)] {
        for (i, k) in arities.iter().enumerate() {
            sites.push(Site {
                name: format!("{kind}{i}"),
                kind: kind.into(),
                params: vec![vec![1]; 1 << k],
                ..Site::default()
            });
        }
    }
    Device {
        schema: 2,
        part: "tables".into(),
        package: "logic".into(),
        revision: "2".into(),
        switches_sha256: String::new(),
        timing: Default::default(),
        lut_inputs: 4,
        wires: 1,
        bits: 8,
        ones: vec![],
        sites,
        recipe: serde_json::from_value(serde_json::json!({
            "order":"msb", "crc":"ccitt_false",
            "frames":[{"reset":true, "source":[0,1], "checksum":true}]
        }))
        .unwrap(),
    }
}

fn count(c: &Circuit, kind: &str) -> usize {
    c.cells.iter().filter(|cell| cell.kind == kind).count()
}

#[test]
fn packed_capture_keeps_the_clock_and_the_low_to_high_address_order() {
    let source = include_str!("../experiments/stage187/ice/flags.xum");
    let design = xumi::compile("flags.xum", source, &Default::default()).unwrap();
    let covers = alternatives(&design, &device(&[2, 3, 4, 4])).unwrap();
    let first = &covers[0].1;
    assert_eq!(count(first, "registered_table"), 4);
    assert_eq!(count(first, "truth:0000000100011111"), 1);
    assert_eq!(count(first, "dff") + count(first, "lut"), 0);
    assert!(covers.iter().any(|(_, c)| count(c, "dff") == 4));

    for x in 0usize..16 {
        let input = |i: usize| x >> i & 1;
        let expected = [
            input(0) ^ input(1),
            input(2) ^ input(3),
            input(0) | input(3),
            input(1) | input(2),
        ];
        let wire = |name: &str| first.cells.iter().find(|c| c.name == name).unwrap().outputs["O"];
        for (i, bit) in expected.into_iter().enumerate() {
            let out = first
                .cells
                .iter()
                .find(|c| c.name == format!("q[{i}]"))
                .unwrap();
            let ff = first
                .cells
                .iter()
                .find(|c| c.outputs.get("Q") == out.inputs.get("I"))
                .unwrap();
            assert_eq!(ff.inputs["CLK"], wire("clk"));
            for row in 0..ff.params.len() {
                let matches = (0..4).all(|k| {
                    ff.inputs.get(&format!("I{k}")).is_none_or(|&net| {
                        let pin = (0..4).find(|n| wire(&format!("x[{n}]")) == net).unwrap();
                        (row >> k & 1) == input(pin)
                    })
                });
                if matches {
                    assert_eq!(usize::from(ff.params[row]), bit);
                }
            }
        }
    }

    let scarce = alternatives(&design, &device(&[1, 2])).unwrap();
    assert_eq!(count(&scarce[0].1, "registered_table"), 1);
    assert_eq!(count(&scarce[0].1, "dff"), 3);
}

#[test]
fn a_combinational_tap_cannot_be_replaced_by_the_sampled_value() {
    let source = "module tapped(in clk:clock, in x:uint[2] @d, out q:bit @d, out tap:bit @d) {
        domain d = rising(clk) reset none
        sync d {
            reg saved: bit
            let value = bit_at(x,0) ^ bit_at(x,1)
            next saved = value
            drive tap = value
            drive q = saved
        }
    }";
    for tap in [true, false] {
        let text = if tap {
            source.to_owned()
        } else {
            source.replace("tap = value", "tap = bit_at(x,0)")
        };
        let design = xumi::compile("tapped.xum", &text, &Default::default()).unwrap();
        let covers = alternatives(&design, &device(&[2])).unwrap();
        assert_eq!(count(&covers[0].1, "registered_table"), usize::from(!tap));
        if tap {
            for (_, circuit) in covers {
                let ff = circuit.cells.iter().find(|c| c.kind == "dff").unwrap();
                let output = circuit.cells.iter().find(|c| c.name == "tap").unwrap();
                assert_eq!(output.inputs["I"], ff.inputs["D"]);
                assert_ne!(output.inputs["I"], ff.outputs["Q"]);
            }
        }
    }
}
