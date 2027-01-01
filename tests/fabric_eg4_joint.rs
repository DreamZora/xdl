//! Restricted one-block pressure graph; the image addresses are specific to
//! this experiment, not a model of the commercial configuration stream.
use serde_json::Value;
use std::collections::BTreeMap;
use xumi::fabric::{
    description::{compile, Description},
    encode, joint,
    pir::Synthesis,
    profile::Profile,
    synth, Circuit, Layout, PinMap,
};
use xumi::project::Project;

const DEVICE: &str = include_str!("../experiments/stage188/eg4/device.toml");
const SOURCE: &str = include_str!("../experiments/stage188/eg4/pair.xum");
const ROWS: &str = include_str!("../experiments/stage188/eg4/rows.hex");
const PADS: &str = include_str!("../experiments/stage188/eg4/pins.json");

// Independent occupancy and drive equations: two M slices, then one L per
// remaining candidate. The combined memory consumes M0/M1; qualification
// consumes L0. The blocked L1 selector and the EN path cannot both conduct.
fn exits(memory: bool, blocked: bool) -> Vec<u8> {
    let mut allowed = Vec::new();
    for (resource, driver) in [(0b0011, 4), (0b0100, 2), (0b1000, 1)] {
        for mask in 0u8..8 {
            let occupied = if memory { 0b0111 } else { 0 };
            let drives_f = mask.count_ones() == 1 && mask & driver != 0;
            let conflict = memory && blocked && mask & 1 != 0;
            if resource & occupied == 0 && drives_f && !conflict {
                allowed.push(mask);
            }
        }
    }
    allowed
}

fn bit(image: &[u8], address: usize) -> u8 {
    image[address / 8] >> (7 - address % 8) & 1
}

// Reconstruct the M mux tree from two selects, the L tree from one.
// No layout, netlist, producer bindings or clock report enters this decoder.
fn truth(image: &[u8], mask: u8) -> bool {
    (0usize..64).all(|x| {
        let row = match mask {
            4 => 32 * (x >> 5) + 16 * ((x >> 4) & 1) + (x & 15),
            2 => 64 + 32 * (x >> 5) + (x & 31),
            1 => 128 + 32 * (x >> 5) + (x & 31),
            _ => return false,
        };
        let expected = u8::from(x & 3 == 3) ^ ((x >> 2).count_ones() as u8 & 1);
        bit(image, row) == expected
    })
}

fn replay(image: &[u8]) -> Result<(), &'static str> {
    if image.len() != 26 || image[24..] != [0xff, 0x3e] {
        return Err("missing control, branch or driver");
    }
    if !truth(image, image[25] >> 5) || (68..128).any(|i| bit(image, i) != 0) {
        return Err("wrong logic or nonzero unused field");
    }
    let mut words = [0u8; 16];
    for (addr, word) in words.iter_mut().enumerate() {
        for lane in 0..4 {
            *word |= bit(image, 4 * addr + lane) << lane;
        }
        if *word != addr as u8 {
            return Err("wrong initial word");
        }
    }
    // First clock is a write, so the previous-write FF's unknown initial
    // value must not matter. Output FFs stay unknown until the first read.
    for mut previous in [false, true] {
        let mut bank = words;
        let mut held = None;
        let mut pending = None;
        for (addr, word) in bank.iter_mut().enumerate() {
            let before = held;
            let value = (addr as u8) ^ 5;
            for (we, data, expected) in [
                (true, value ^ 15, before),
                (true, value, before),
                (false, 0, before),
                (false, 0, Some(value)),
            ] {
                let en = bit(image, 64 + usize::from(we) + 2 * usize::from(previous)) != 0;
                // A collision yields no usable asynchronous datum. The FF
                // bank must not sample on the write or its guarded successor.
                let raw = (!we && pending != Some(addr)).then_some(*word);
                if en && !we {
                    held = Some(raw.ok_or("sampled a collision")?);
                }
                if we {
                    if !en {
                        return Err("dropped a write");
                    }
                    *word = data;
                }
                if held != expected {
                    return Err("wrong capture or hold");
                }
                pending = we.then_some(addr);
                previous = we;
            }
        }
    }
    Ok(())
}

fn verify_paths(report: &Value, memory: &str) {
    let timing = &report["scenarios"];
    assert_eq!(timing["status"], "met", "{timing}");
    let checks = timing["corners"]["bench"]["checks"].as_array().unwrap();
    let worst = |endpoint: &str, pin: &str, check: &str| {
        checks
            .iter()
            .filter(|row| row["endpoint"] == endpoint && row["pin"] == pin && row["check"] == check)
            .map(|row| row["slack_ps"].as_str().unwrap().parse::<i64>().unwrap())
            .min()
            .unwrap_or_else(|| panic!("{endpoint}.{pin} lacks {check}"))
    };
    for phase in ["pulse_high", "pulse_low"] {
        assert_eq!(worst(memory, "CLK", phase), 475);
    }
    for (pin, setup, hold) in [
        ("EN", 908, 26),
        ("WE", 928, 26),
        ("A0", 921, 29),
        ("A1", 935, 23),
        ("A2", 935, 23),
        ("A3", 935, 23),
        ("D0", 935, 23),
        ("D1", 935, 23),
        ("D2", 935, 23),
        ("D3", 935, 23),
    ] {
        assert_eq!(worst(memory, pin, "setup"), setup, "{pin} setup");
        assert_eq!(worst(memory, pin, "hold"), hold, "{pin} hold");
    }
    assert_eq!(worst("f", "I", "setup"), 829);
    assert_eq!(worst("f", "I", "hold"), 63);
    for lane in 0..4 {
        let out = format!("q[{lane}]");
        assert_eq!(worst(&out, "I", "setup"), 883);
        assert_eq!(worst(&out, "I", "hold"), 43);
    }
}

fn image(desc: &Description, c: &Circuit, pins: &PinMap, layout: &Layout) -> Vec<u8> {
    let bits = desc.device.configure(&desc.graph, c, pins, layout).unwrap();
    let pools =
        joint::verify_bits(c, &desc.device, &desc.graph, layout, &desc.bindings, &bits).unwrap();
    assert_eq!(pools["trunk"], 1);
    if c.cells
        .iter()
        .any(|cell| cell.kind.starts_with("ram_hold_"))
    {
        assert_eq!(
            [pools["M"], pools["L"], pools["ff"], pools["writer"]],
            [2, 2, 5, 1]
        );
    }
    encode::encode(&bits, &desc.device.recipe).unwrap()
}

fn check_initial_placements(desc: &Description, original: &Circuit, pads: &PinMap) {
    // Project just F's live cone out of the SAME compact cover. No second
    // source or revised truth table is used for the provisional placement.
    let mut c = original.clone();
    c.cells.retain(|cell| match cell.kind.as_str() {
        "input" => cell.name.starts_with("x["),
        "lut" => cell.params.len() == 64,
        "output" => cell.name == "f",
        _ => false,
    });
    let mut pins = pads.clone();
    pins.retain(|name, _| name.starts_with("x[") || name == "f");
    let plans =
        joint::solve_with_report(&c, &desc.device, &desc.graph, &pins, &desc.bindings, 1).unwrap();
    assert!(plans.exhaustive);
    let mut actual = Vec::new();
    for layout in &plans.layouts {
        let bytes = image(desc, &c, &pins, layout);
        assert_eq!(bytes.len(), 26);
        assert_eq!(bytes[24], 0x0c);
        let mask = bytes[25] >> 5;
        assert_eq!(bytes[25] & 31, 0);
        assert!(truth(&bytes, mask));
        for (position, block) in bytes[..24].as_chunks::<8>().0.iter().enumerate() {
            if mask != 4 >> position {
                assert_eq!(*block, [0; 8]);
            }
        }
        actual.push(mask);
    }
    assert_eq!(actual, exits(false, false));
}

#[test]
fn memory_and_write_control_leave_one_exit_then_block_and_restore_it() {
    let build = Project::default()
        .build_with_images(
            &BTreeMap::from([("pair.xum".into(), SOURCE.into())]),
            "pair.xum",
            &Default::default(),
            &[],
            &BTreeMap::from([("DATA".into(), ROWS.into())]),
        )
        .unwrap();
    let design = build.simulation_design().unwrap();
    let view = Synthesis {
        design: &design,
        timing: &build.timing,
    };
    let board: Value = serde_json::from_str(PADS).unwrap();
    let pins: PinMap = serde_json::from_value(board["pins"].clone()).unwrap();
    let open = compile(DEVICE).unwrap();
    let shut = compile(&DEVICE.replace(
        "[{bit=202,value=true}]",
        "[{bit=202,value=true},{bit=194,value=false}]",
    ))
    .unwrap();
    let covers = synth::alternatives(&design, &open.device).unwrap();
    let c = &covers[0].1;
    let memory = c
        .cells
        .iter()
        .find(|cell| cell.kind.starts_with("ram_hold_"))
        .unwrap();
    check_initial_placements(&open, c, &pins);
    let solve = |desc: &Description| {
        joint::solve_with_report(c, &desc.device, &desc.graph, &pins, &desc.bindings, 1)
    };
    let full = solve(&open).unwrap();
    assert!(full.exhaustive);
    for (attempt, owner) in [("both_m", "storage"), ("first_l", "write_control")] {
        assert!(
            full.conflicts
                .iter()
                .any(|msg| msg.contains(attempt) && msg.contains(owner)),
            "{:?}",
            full.conflicts
        );
    }
    let captures: Vec<_> = full
        .layouts
        .iter()
        .map(|layout| image(&open, c, &pins, layout))
        .collect();
    assert_eq!(
        captures.iter().map(|b| b[25] >> 5).collect::<Vec<_>>(),
        exits(true, false)
    );
    let initial = &captures[0];
    replay(initial).unwrap();
    for i in 0..208 {
        let mut bad = initial.clone();
        bad[i / 8] ^= 1 << (7 - i % 8);
        assert!(replay(&bad).is_err(), "missed fault at bit {i}");
        if i == 66 {
            assert_eq!(replay(&bad), Err("sampled a collision"));
        }
    }
    assert!(exits(true, true).is_empty());
    let error = solve(&shut).unwrap_err();
    assert!(
        error.contains("no feasible") && error.contains("bit 194"),
        "{error}"
    );
    let again = solve(&open).unwrap();
    assert_eq!(again.layouts.len(), 1);
    assert_eq!(again.layouts[0].sites, full.layouts[0].sites);
    assert_eq!(again.layouts[0].routes, full.layouts[0].routes);
    assert_eq!(image(&open, c, &pins, &again.layouts[0]), *initial);
    for profile in Profile::ALL {
        let run = |desc| view.run(desc, &pins, 1, Some(profile));
        let selected = run(&open).unwrap();
        assert_eq!(selected.image, *initial, "{profile}");
        replay(&selected.image).unwrap();
        verify_paths(&selected.analysis, &memory.name);
        let reasons = selected.optimization["search_conflicts"]
            .as_array()
            .unwrap();
        for owner in ["storage", "write_control"] {
            assert!(
                reasons.iter().any(|row| row["mapping"] == selected.mapping
                    && row["reason"].as_str().unwrap().contains(owner)),
                "{profile}: {reasons:?}"
            );
        }
        let error = run(&shut).err().expect("last exit is blocked");
        assert!(error.contains("bit 194"), "{profile}: {error}");
        assert_eq!(run(&open).unwrap().image, *initial, "{profile}");
    }
}
