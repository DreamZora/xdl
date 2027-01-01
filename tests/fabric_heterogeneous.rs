//! Public logic-only checks. Interpret the exported cells directly by physical
//! pin number, never by the mapper's cut order or the Xumi simulator.
use std::collections::BTreeMap;
use xumi::fabric::{
    synth::{alternatives, synthesize},
    Circuit, Device, Site,
};
use xumi::ir::Design;

fn design(source: &str) -> Design {
    xumi::compile("logic.xum", source, &Default::default()).unwrap()
}

fn device(arities: &[usize], fixed: &[&str]) -> Device {
    let mut sites: Vec<_> = ["input", "output", "clock", "dff"]
        .into_iter()
        .chain(fixed.iter().copied())
        .map(|kind| Site {
            name: kind.into(),
            kind: kind.into(),
            ..Site::default()
        })
        .collect();
    for (index, k) in arities.iter().enumerate() {
        sites.push(Site {
            name: format!("site_{index}"),
            kind: "lut".into(),
            params: vec![vec![1]; 1 << k],
            ..Site::default()
        });
    }
    Device {
        schema: 2,
        switches_sha256: String::new(),
        timing: Default::default(),
        part: "logic".into(),
        package: "fixture".into(),
        revision: "2".into(),
        lut_inputs: arities.iter().copied().max().unwrap_or_default(),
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

fn input(name: &str) -> usize {
    if name == "x" {
        return 0;
    }
    name.strip_prefix("x[")
        .unwrap()
        .trim_end_matches(']')
        .parse()
        .unwrap()
}

fn address(pin: &str) -> usize {
    1 << pin.strip_prefix('I').unwrap().parse::<usize>().unwrap()
}

// Feed-forward cones and, for the registered case, a single rising edge.
// Each fixture cell drives at most one net. Missing bits stay unknown.
fn sample(circuit: &Circuit, x: u128) -> BTreeMap<&str, u8> {
    let mut nets = vec![None; circuit.cells.len()];
    for cell in &circuit.cells {
        let value = match cell.kind.as_str() {
            "input" => (x >> input(&cell.name)) as u8 & 1,
            "clock" => 1,
            "output" | "dff" => continue,
            kind => {
                let mut row = 0;
                for (pin, &net) in &cell.inputs {
                    if nets[net].expect("undriven logic input") == 1 {
                        row |= address(pin);
                    }
                }
                if kind == "lut" {
                    cell.params[row]
                } else {
                    assert!(cell.params.is_empty());
                    kind.strip_prefix("truth:").unwrap().as_bytes()[row] - b'0'
                }
            }
        };
        assert!(value <= 1);
        assert!(nets[cell.outputs["O"]].replace(value).is_none());
    }
    for cell in circuit.cells.iter().filter(|c| c.kind == "dff") {
        assert_eq!(nets[cell.inputs["CLK"]], Some(1));
        let d = nets[cell.inputs["D"]].expect("unknown data at first edge");
        assert!(nets[cell.outputs["Q"]].replace(d).is_none());
    }
    circuit
        .cells
        .iter()
        .filter(|c| c.kind == "output")
        .map(|c| {
            (
                c.name.as_str(),
                nets[c.inputs["I"]].expect("undriven output"),
            )
        })
        .collect()
}

fn table_rows(circuit: &Circuit) -> Vec<usize> {
    let mut sizes: Vec<_> = circuit
        .cells
        .iter()
        .filter(|c| c.kind == "lut")
        .map(|c| c.params.len())
        .collect();
    sizes.sort_unstable();
    sizes
}

#[test]
fn full_tables_and_split_covers_agree_on_every_row() {
    for k in [7, 9] {
        let mut expr = "(bit_at(x, 0) & bit_at(x, 1))".to_owned();
        for i in 2..k {
            expr.push_str(&format!(" ^ bit_at(x, {i})"));
        }
        let d = design(&format!(
            "module cone(in x:uint[{k}], out q:bit) {{ drive q = {expr} }}"
        ));
        let mut sizes = vec![2; k - 1];
        sizes.push(k);
        let covers = alternatives(&d, &device(&sizes, &[])).unwrap();
        let rows = 1usize << k;
        let expected = |x: usize| u8::from(x & 3 == 3) ^ ((x >> 2).count_ones() as u8 & 1);
        let first_error =
            |c: &Circuit| (0..rows).find(|&x| sample(c, x as u128)["q"] != expected(x));
        assert_eq!(table_rows(&covers[0].1), [rows]);
        assert!(covers.iter().any(|(_, c)| table_rows(c) == vec![4; k - 1]));
        let mut single_pins = Vec::new();
        for (label, c) in &covers {
            assert_eq!(first_error(c), None, "{label} k={k}");
            if table_rows(c) == [rows] {
                let cell = c.cells.iter().find(|c| c.kind == "lut").unwrap();
                single_pins.push(cell.inputs["I0"]);
            }
        }
        assert!(single_pins.contains(&0) && single_pins.contains(&(k - 1)));

        let mut broken = covers[0].1.clone();
        let swap_wires = |c: &mut Circuit| {
            let cell = c.cells.iter_mut().find(|c| c.kind == "lut").unwrap();
            let first = cell.inputs["I0"];
            let last = cell.inputs.insert(format!("I{}", k - 1), first).unwrap();
            cell.inputs.insert("I0".into(), last);
        };
        swap_wires(&mut broken);
        assert_eq!(first_error(&broken), Some(1));
        swap_wires(&mut broken);
        let flip = |c: &mut Circuit| {
            c.cells.iter_mut().find(|c| c.kind == "lut").unwrap().params[rows - 1] ^= 1;
        };
        flip(&mut broken);
        assert_eq!(first_error(&broken), Some(rows - 1));
        flip(&mut broken);
        assert_eq!(first_error(&broken), None);
    }
}

#[test]
fn mixed_covers_reserve_each_size_instead_of_padding_to_the_device_maximum() {
    let d = design(
        "module mixed(in x:uint[6], out inv:bit, out pair:bit, out quad:bit) {
        drive inv = !bit_at(x,5)
        drive pair = bit_at(x,3) & bit_at(x,4)
        drive quad = bit_at(x,0) ^ bit_at(x,1) ^ bit_at(x,2) ^ bit_at(x,3)
    }",
    );
    let covers = alternatives(&d, &device(&[1, 2, 2, 2, 2, 4], &[])).unwrap();
    assert_eq!(table_rows(&covers[0].1), [2, 4, 16]);
    for (_, c) in covers {
        assert!(table_rows(&c).iter().all(|n| [2, 4, 16].contains(n)));
        for x in 0..64 {
            let q = sample(&c, x);
            assert_eq!(q["inv"], u8::from(x < 32));
            assert_eq!(q["pair"], u8::from(x & 24 == 24));
            assert_eq!(q["quad"], (x & 15).count_ones() as u8 & 1);
        }
    }
    let twins = design(
        "module twins(in x:uint[6], out a:bit, out b:bit) {
        drive a = bit_at(x,0) ^ bit_at(x,1) ^ bit_at(x,2)
        drive b = bit_at(x,3) ^ bit_at(x,4) ^ bit_at(x,5)
    }",
    );
    let chosen = synthesize(&twins, &device(&[2, 2, 3], &[])).unwrap();
    assert_eq!(table_rows(&chosen), [4, 4, 8]);
    for x in 0..64 {
        let q = sample(&chosen, x);
        assert_eq!(q["a"], (x & 7).count_ones() as u8 & 1);
        assert_eq!(q["b"], (x >> 3).count_ones() as u8 & 1);
    }
}

#[test]
fn the_union_of_the_two_boundaries_fits_without_an_extra_address_pin() {
    for terms in [
        "let v = (a ^ c) | (b ^ d) let u = a | b",
        "let u = a | b let v = (a ^ c) | (b ^ d)",
    ] {
        let d = design(&format!(
            "module pair(in x:uint[4], out first:bit, out second:bit) {{
                let a = bit_at(x,0) let b = bit_at(x,1)
                let c = bit_at(x,2) let d = bit_at(x,3)
                {terms}
                drive first = u & v
                drive second = b & !(a ^ c)
            }}"
        ));
        for width in [4, 3, 4] {
            let covers = alternatives(&d, &device(&[3, width], &[])).unwrap();
            let direct = covers.iter().any(|(_, c)| table_rows(c).len() == 2);
            assert_eq!(direct, width == 4);
            if direct {
                assert!(covers.iter().any(|(_, c)| table_rows(c) == [8, 16]));
            }
            for (_, c) in covers {
                for x in 0..16 {
                    let q = sample(&c, x);
                    assert_eq!(q["first"], u8::from(x & 3 != 0 && x & 3 != x >> 2));
                    assert_eq!(q["second"], u8::from(x & 2 != 0 && x & 1 == (x >> 2) & 1));
                }
            }
        }
    }
}

#[test]
fn preserving_fixed_gate_boundaries_keeps_a_shared_combination_live() {
    let d = design(
        "module two(in x:uint[6], out gate:bit, out tone:bit) {
            let clear = bit_at(x,0)
            let pulse = (bit_at(x,1) ^ bit_at(x,2)) & !bit_at(x,3)
            drive gate = !clear & (bit_at(x,4) & pulse)
            drive tone = !clear & (bit_at(x,5) ^ pulse)
        }",
    );
    for gates in [2, 1, 2] {
        let dev = device(&[2, 2, 3, 3, 3], &["truth:0010"; 2][..gates]);
        let mut found = false;
        for (_, c) in alternatives(&d, &dev).unwrap() {
            let fixed = c.cells.iter().filter(|c| c.kind == "truth:0010").count();
            if table_rows(&c) == [4, 4, 8] && fixed == 2 {
                found = true;
                let shared = c
                    .cells
                    .iter()
                    .find(|c| c.params.len() == 8)
                    .unwrap()
                    .outputs["O"];
                assert!(c
                    .cells
                    .iter()
                    .filter(|c| c.params.len() == 4)
                    .all(|c| c.inputs.values().any(|&net| net == shared)));
            }
            for x in 0..64 {
                let pulse = matches!(x & 14, 2 | 4);
                let q = sample(&c, x);
                assert_eq!(q["gate"], u8::from(x & 17 == 16 && pulse));
                assert_eq!(q["tone"], u8::from(x & 1 == 0 && (pulse ^ (x & 32 != 0))));
            }
        }
        assert_eq!(found, gates == 2);
    }
}

#[test]
fn a_fixed_function_can_exchange_inputs_but_not_truth_values() {
    for (expression, gate, wrong, row) in [
        ("a & !b", "truth:0010", "truth:0001", 1),
        ("a & b & !c", "truth:00000010", "truth:00000011", 3),
    ] {
        let d = design(&format!(
            "module test_gate(in x:uint[3], out q:bit) {{
                let a = bit_at(x,0) let b = bit_at(x,1) let c = bit_at(x,2)
                drive q = {expression}
            }}"
        ));
        for mode in [gate, wrong, gate] {
            let result = alternatives(&d, &device(&[], &[mode]));
            if mode == wrong {
                assert!(result.unwrap_err().contains("no matching"));
                continue;
            }
            for (_, c) in result.unwrap() {
                assert!(table_rows(&c).is_empty());
                let mask = if row == 1 { 3 } else { 7 };
                for x in 0..8 {
                    assert_eq!(sample(&c, x)["q"], u8::from(x & mask == row));
                }
            }
        }
    }
}

#[test]
fn one_input_and_fixed_only_devices_do_not_invent_binary_tables() {
    let inv = design("module negate(in x:bit, out q:bit) { drive q = !x }");
    let unary = device(&[1], &[]);
    let c = synthesize(&inv, &unary).unwrap();
    assert_eq!(table_rows(&c), [2]);
    for x in [0, 1] {
        assert_eq!(sample(&c, x)["q"], 1 - x as u8);
    }
    let d =
        design("module two(in x:uint[2], out q:bit) { drive q = !(bit_at(x,0) & bit_at(x,1)) }");
    assert!(alternatives(&d, &unary)
        .unwrap_err()
        .contains("no matching"));
    let direct = design("module bypass(in x:bit, out q:bit) { drive q = x }");
    let c = synthesize(&direct, &device(&[], &[])).unwrap();
    assert_eq!(c.cells.len(), 2);
    for x in [0, 1] {
        assert_eq!(sample(&c, x)["q"], x as u8);
    }
    let and_only = device(&[], &["truth:0001"]);
    assert!(alternatives(&d, &and_only)
        .unwrap_err()
        .contains("no matching"));
    for modes in [vec!["truth:0001", "truth:10"], vec!["truth:1110"]] {
        for (_, c) in alternatives(&d, &device(&[], &modes)).unwrap() {
            assert!(table_rows(&c).is_empty());
            assert_eq!(c.cells.len(), modes.len() + 3);
            for x in 0..4 {
                assert_eq!(sample(&c, x)["q"], u8::from(x != 3));
            }
        }
    }
}

fn tree(start: usize, width: usize) -> String {
    if width == 1 {
        return format!("bit_at(x,{start})");
    }
    let half = width / 2;
    format!(
        "({} ^ {})",
        tree(start, half),
        tree(start + half, width - half)
    )
}

#[test]
fn sixty_five_independent_leaves_are_not_a_dense_truth_address() {
    let parity = |n| {
        design(&format!(
            "module parity(in x:uint[65], out q:bit) {{ drive q = {} }}",
            tree(0, n)
        ))
    };
    let dev = device(&[3; 64], &[]);
    let all = (1u128 << 65) - 1;
    for (_, c) in alternatives(&parity(65), &dev).unwrap() {
        // Prove the union is disjoint and each local table is exactly
        // parity on its connected pins, including all unused address rows.
        let mut support = vec![0u128; c.cells.len()];
        for cell in &c.cells {
            match cell.kind.as_str() {
                "input" => support[cell.outputs["O"]] = 1 << input(&cell.name),
                "output" => continue,
                "lut" => {
                    let mut leaves = 0;
                    let mut mask = 0;
                    for (pin, &net) in &cell.inputs {
                        assert_ne!(support[net], 0);
                        assert_eq!(leaves & support[net], 0);
                        leaves |= support[net];
                        mask |= address(pin);
                    }
                    for (row, &value) in cell.params.iter().enumerate() {
                        assert_eq!(value, (row & mask).count_ones() as u8 & 1);
                    }
                    support[cell.outputs["O"]] = leaves;
                }
                kind => panic!("unexpected {kind}"),
            }
        }
        let output = c.cells.iter().find(|c| c.kind == "output").unwrap();
        assert_eq!(support[output.inputs["I"]], all);
        assert_eq!(sample(&c, all)["q"], 1);
        for i in 0..65 {
            assert_eq!(sample(&c, 1 << i)["q"], 1);
            for j in 0..i {
                assert_eq!(sample(&c, (1 << i) | (1 << j))["q"], 0);
            }
        }
    }
    let missing = synthesize(&parity(64), &dev).unwrap();
    assert_eq!(sample(&missing, 1 << 64)["q"], 0);
}

#[test]
fn explicit_shift_slices_keep_the_first_edge_and_signed_extension() {
    let source = include_str!("../experiments/stage187/logic/shift_slice.xum");
    let dev = device(&[1, 2, 4], &[]);
    let bad = design(&source.replace("again == 0", "again != 0"));
    assert_eq!(sample(&synthesize(&bad, &dev).unwrap(), 1)["q"], 0);
    for (_, c) in alternatives(&design(source), &dev).unwrap() {
        assert_eq!(c.cells.iter().filter(|c| c.kind == "dff").count(), 1);
        for x in [1, 0, 2, 3] {
            let y = sample(&c, x);
            assert_eq!(y["q"], 1);
            assert_eq!(y["sign_copy"], (x >> 1) as u8);
        }
    }
}

#[test]
fn legacy_schema_retains_one_cover_and_the_original_arity_check() {
    let d = design("module two(in x:uint[2], out q:bit) { drive q = bit_at(x,0) & bit_at(x,1) }");
    let mut legacy = device(&[2], &[]);
    legacy.schema = 1;
    let covers = alternatives(&d, &legacy).unwrap();
    assert_eq!(covers.len(), 1);
    let cell = covers[0].1.cells.last().unwrap();
    assert_eq!(cell.name, "$lut4");
    assert_eq!(cell.params, [0, 0, 0, 1]);
    for k in [1, 9] {
        legacy.lut_inputs = k;
        assert_eq!(
            synthesize(&d, &legacy).unwrap_err(),
            "fabric requires LUT arity in 2..=8"
        );
    }
}
