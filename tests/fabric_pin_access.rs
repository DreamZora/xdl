//! Exercise remapped physical data pins independently of the technology
//! mapper. The bytes include unused high and low axes and a separate clock.
use serde_json::Value;
use xumi::fabric::{
    description,
    pir::{incremental::Proposal, Fabric, Synthesis},
    profile::Profile,
    PinMap,
};

const CLOCKED: &str = include_str!("../experiments/stage187/structures/sampled/device.toml");
const SOURCE: &str = include_str!("../experiments/stage187/structures/sampled/demo.xum");
const BOARD: &str = include_str!("../experiments/stage187/structures/sampled/pins.json");

fn pads(json: &str) -> PinMap {
    let board: Value = serde_json::from_str(json).unwrap();
    serde_json::from_value(board["pins"].clone()).unwrap()
}

#[test]
fn a_three_cycle_of_registered_data_pins_leaves_the_clock_untouched() {
    let rewired = CLOCKED.replace(r#"A="a",B="b",C="c""#, r#"A="c",B="a",C="b""#);
    let pins = pads(BOARD);
    for falling in [false, true] {
        let edge = if falling { "falling" } else { "rising" };
        let part = description::compile(&rewired.replace("rising", edge)).unwrap();
        let fabric = Fabric::from_description(&part).for_session();
        let compile = |s: &str| {
            xumi::compile_with_timing(
                "sample.xum",
                &s.replace("rising", edge),
                &Default::default(),
                &[],
            )
            .unwrap()
        };
        let source = compile(SOURCE);
        let view = Synthesis {
            design: &source.design,
            timing: &source.timing,
        };
        let mut result = view
            .run_indexed(&fabric, &part.bindings, &pins, 1, None, None)
            .unwrap();
        assert!(result.mapping.contains("reachable"), "{}", result.mapping);
        let cells = &result.circuit.cells;
        let pin = |name: &str| cells.iter().find(|c| c.name == name).unwrap().outputs["O"];
        let kind = if falling {
            "registered_table_falling"
        } else {
            "registered_table"
        };
        let table = cells.iter().find(|c| c.kind == kind).unwrap();
        assert_eq!(table.inputs["CLK"], pin("clk"));
        for (input, wire) in [("I0", "c"), ("I1", "a"), ("I2", "b")] {
            assert_eq!(table.inputs[input], pin(wire));
        }
        let word = u16::from_le_bytes(result.image.as_slice().try_into().unwrap());
        assert_eq!(word & 0xff00, 0x8100);
        // Physical address C,A,B corresponds to b,c,a after this change.
        for row in 0..8u16 {
            let (a, b, c) = ((row >> 2) & 1, row & 1, (row >> 1) & 1);
            let offset = [0, 7, 2, 6, 4, 5, 1, 3][row as usize];
            assert_eq!((word >> offset) & 1, (a & !b) ^ c);
        }

        let saved = Proposal::capture(&fabric, &mut result).unwrap();
        let changed = compile(&SOURCE.replace("(a & !b) ^ c", "(a & b) ^ c"));
        let edit = Synthesis {
            design: &changed.design,
            timing: &changed.timing,
        };
        let (mut hot, used) = saved
            .reconsider(&edit, &fabric, &part.bindings, &pins, None)
            .unwrap()
            .unwrap();
        let clean = edit.run(&part, &pins, 1, None).unwrap();
        assert_eq!(used["action"], "reuse");
        assert_ne!(result.image, hot.image);
        assert_eq!(hot.image, clean.image);
        assert_eq!(hot.circuit, clean.circuit);
        assert_eq!(hot.layout.routes, clean.layout.routes);
        let undo = Proposal::capture(&fabric, &mut hot).unwrap();
        assert_eq!(
            undo.reconsider(&view, &fabric, &part.bindings, &pins, None)
                .unwrap()
                .unwrap()
                .0
                .image,
            result.image
        );
    }
}

#[test]
fn a_disabled_primary_input_requires_a_new_truth_table_assignment() {
    let raw = include_str!("../experiments/stage188/reachable/device.toml");
    let expanded = raw.replace(
        "switches = [\n",
        concat!(
            "switches = [\n",
            "    {name=\"direct\",from=\"p1\",to=\"u0\",writes=[{bit=38,value=true}]},\n",
        ),
    ) + "\ndirect = [5,10]\n";
    let part = description::compile(&expanded).unwrap();
    let board = pads(include_str!("../experiments/stage188/reachable/pins.json"));
    let source = include_str!("../experiments/stage188/reachable/permit.xum");
    let top = xumi::compile_with_timing("permit.xum", source, &Default::default(), &[]).unwrap();
    let view = Synthesis {
        design: &top.design,
        timing: &top.timing,
    };
    let fabric = Fabric::from_description(&part);
    let restricted = fabric.with_disabled_switches(&["direct".into()]).unwrap();
    let run = |fabric| {
        view.run_indexed(fabric, &part.bindings, &board, 1, None, None)
            .unwrap()
    };
    let baseline = run(&fabric);
    assert_ne!(baseline.image[4] & 0x40, 0);
    let rerouted = run(&restricted);
    assert!(rerouted.mapping.contains("reachable"));
    assert_eq!(rerouted.image[4] & 0x4f, 0x0e);
    for row in 0..32 {
        let request = (row >> 2) & 1;
        let inhibit = (row >> 4) & 1;
        assert_eq!(
            (rerouted.image[row / 8] >> (row % 8)) & 1,
            (request & !inhibit) as u8
        );
    }
    assert_eq!(run(&fabric).image, baseline.image);
}

#[test]
fn sparse_assignment_survives_all_profiles_and_uses_actual_resource_costs() {
    let source = include_str!("../experiments/stage188/pass_lut/bridge_pair.xum");
    let board = pads(include_str!("../experiments/stage188/pass_lut/pins.json"));
    let raw = include_str!("../experiments/stage188/pass_lut/device.toml");
    let sparse = raw.replace(r#"inputs=["l","r","s","t"]"#, r#"inputs=["s","t","l","r"]"#);
    let old = description::compile(raw).unwrap();
    let desc = description::compile(&sparse).unwrap();
    let top = xumi::compile_with_timing("pass.xum", source, &Default::default(), &[]).unwrap();
    let view = Synthesis {
        design: &top.design,
        timing: &top.timing,
    };
    for goal in Profile::ALL {
        let prior = view.run(&old, &board, 1, Some(goal)).unwrap();
        let actual = view.run(&desc, &board, 1, Some(goal)).unwrap();
        assert!(actual.mapping.contains("reachable"), "{}", actual.mapping);
        assert_eq!(actual.image, prior.image);
        assert_eq!(actual.layout.sites, prior.layout.sites);
        assert_eq!(actual.layout.routes, prior.layout.routes);
        assert_eq!(
            actual.optimization["candidates"].as_array().unwrap().len(),
            8
        );
    }
    let reversed = sparse.replace("from = \"fb\"\nto = \"ib\"", "from = \"ib\"\nto = \"fb\"");
    assert!(view
        .run(&description::compile(&reversed).unwrap(), &board, 1, None)
        .is_err());
}
