//! Direct O6 -> IMUX -> I2 in a two-tile projection, not a full-chip model.
use std::collections::BTreeSet;
use xumi::fabric::{description, encode, joint, Cell, Circuit, PinMap};

const WINDOW: &str = include_str!("../experiments/stage194/targets/xc7-window/device.toml");
const POOL: &str = "xc7a35t_lut6";

#[test]
fn one_more_claim_exhausts_the_part_limit_without_removing_a_site_or_a_route() {
    let pair = Circuit {
        cells: vec![
            Cell {
                name: "one".into(),
                kind: "lut".into(),
                outputs: [("O".into(), 0)].into(),
                params: vec![1; 64],
                ..Cell::default()
            },
            Cell {
                name: "invert".into(),
                kind: "lut".into(),
                inputs: [("I2".into(), 0)].into(),
                outputs: [("O".into(), 1)].into(),
                params: (0..64).map(|i| u8::from(i & 4 == 0)).collect(),
            },
        ],
    };
    let pins = PinMap::new();
    let window = description::compile(WINDOW).unwrap();
    let limit = window.bindings["pools"][POOL].as_u64().unwrap();
    assert_eq!(limit, 20_800);

    // From X-Ray's fixed pin pairs and INT_L IMUX0/1,16/17,22/23,38/39.
    let mut expected = BTreeSet::new();
    for (x, other) in [(0, 1), (1, 0)] {
        for (src, dst) in [('A', 'A'), ('A', 'B'), ('D', 'C'), ('D', 'D')] {
            expected.insert((
                format!("SLICE_X{x}Y25.{src}6LUT"),
                format!("SLICE_X{other}Y25.{dst}6LUT"),
            ));
        }
    }
    let solve = |d: &description::Description| {
        joint::solve_with_report(&pair, &d.device, &d.graph, &pins, &d.bindings, 1)
    };
    let baseline = solve(&window).unwrap();
    assert!(baseline.exhaustive);
    assert_eq!(baseline.layouts.len(), expected.len());
    // Model only the remaining budget; do not invent placements for the rest.
    for reserved in [20_798, 20_799, 20_798] {
        let text = WINDOW.replace(
            "xc7a35t_lut6 = 20800",
            &format!("{POOL} = {}", limit - reserved),
        );
        let d = description::compile(&text).unwrap();
        if reserved == 20_799 {
            let error = solve(&d).unwrap_err();
            assert!(
                error.contains("pool xc7a35t_lut6 capacity 1, used 1, requested 1"),
                "{error}"
            );
            for layout in &baseline.layouts {
                let error =
                    joint::verify(&pair, &d.device, &d.graph, layout, &d.bindings).unwrap_err();
                assert!(
                    error.contains("pool xc7a35t_lut6 exceeds capacity 1"),
                    "{error}"
                );
            }
            continue;
        }
        let report = solve(&d).unwrap();
        assert!(report.exhaustive);
        assert_eq!(report.layouts.len(), expected.len());
        let mut actual = BTreeSet::new();
        for layout in &report.layouts {
            let used = joint::verify(&pair, &d.device, &d.graph, layout, &d.bindings).unwrap();
            assert_eq!(used[POOL], 2);
            let src = &d.device.sites[layout.sites[0]].name;
            let dst = &d.device.sites[layout.sites[1]].name;
            if src == "SLICE_X0Y25.A6LUT" && dst == "SLICE_X1Y25.A6LUT" {
                let bits = d.device.configure(&d.graph, &pair, &pins, layout).unwrap();
                let image = encode::encode(&bits, &d.device.recipe).unwrap();
                assert_eq!(image.len(), 128);
                let bit = |address: usize| image[address / 8] >> (address % 8) & 1;
                assert_eq!([1, 129, 193, 257, 321].map(bit), [1, 1, 0, 1, 1]);
                // X-Ray rows 0 and 4 on each side: only I2 changed.
                assert_eq!([783, 781, 399, 397].map(bit), [1, 1, 1, 0]);
            }
            actual.insert((src.clone(), dst.clone()));
        }
        assert_eq!(actual, expected);
    }
}
