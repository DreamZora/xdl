//! Mode presence follows the live circuit. Precision-specific multiply
//! capacity and the first missing cell must survive a sparse inventory.
use xumi::fabric::{synth::synthesize, Device, Site};

fn site(kind: &str) -> Site {
    Site {
        kind: kind.into(),
        ..Site::default()
    }
}

fn device() -> Device {
    // Pure technology mapping, before site and pin feasibility.
    Device {
        schema: 1,
        switches_sha256: String::new(),
        timing: Default::default(),
        part: "mode_fixture".into(),
        package: "none".into(),
        revision: "1".into(),
        lut_inputs: 2,
        wires: 1,
        bits: 8,
        ones: vec![],
        sites: vec![site("input"), site("output")],
        recipe: serde_json::from_value(serde_json::json!({
            "order":"msb","crc":"ccitt_false","frames":[{"source":[0,1]}]
        }))
        .unwrap(),
    }
}

#[test]
fn late_modes_are_not_absent_or_required_for_unused_logic() {
    let xor = xumi::compile(
        "demo.xum",
        include_str!("../experiments/stage184/description/examples/demo.xum"),
        &Default::default(),
    )
    .unwrap();
    let wire = xumi::compile(
        "direct.xum",
        "module direct(in x:bit, out q:bit) {drive q=x}",
        &Default::default(),
    )
    .unwrap();
    let mut chip = device();
    chip.sites.extend((0..4096).map(|_| site("dff")));
    chip.sites.push(site("lut"));
    let first = synthesize(&xor, &chip).unwrap();
    let table = first.cells.iter().find(|c| c.kind == "lut").unwrap();
    assert_eq!(table.params, [0, 1, 1, 0]);
    chip.sites.pop();
    assert!(synthesize(&xor, &chip).unwrap_err().contains("no lut mode"));
    let cells = synthesize(&wire, &chip).unwrap().cells;
    assert_eq!(cells.len(), 2);
    assert_eq!(cells[0].outputs["O"], cells[1].inputs["I"]);
    chip.sites.push(site("lut"));
    let recovered = synthesize(&xor, &chip).unwrap();
    assert_eq!(
        serde_json::to_vec(&first).unwrap(),
        serde_json::to_vec(&recovered).unwrap()
    );
    chip.sites.reverse();
    chip.sites.truncate(1);
    assert_eq!(
        synthesize(&xor, &chip).unwrap_err(),
        "demo: no input mode for a"
    );
}

#[cfg(feature = "full-product")]
#[test]
fn only_exact_hard_products_count_and_the_last_one_stays_valid() {
    let design = xumi::compile(
        "pair.xum",
        "module pair(in x:uint[2],in y:uint[2],in z:uint[2],out a:uint[4],out b:uint[4]) {
        drive a=umul(x,y)
        drive b=umul(y,z)
    }",
        &Default::default(),
    )
    .unwrap();
    let mut chip = device();
    chip.sites.extend([site("lut"), site("umul_2x3")]);
    for count in 0..=2 {
        let result = synthesize(&design, &chip).unwrap();
        assert_eq!(
            result
                .cells
                .iter()
                .filter(|cell| cell.kind == "umul_2x2")
                .count(),
            count
        );
        assert!(!result.cells.iter().any(|cell| cell.kind == "umul_2x3"));
        assert_eq!(
            result.cells.iter().any(|cell| cell.kind == "lut"),
            count < 2
        );
        chip.sites.push(site("umul_2x2"));
    }
}
