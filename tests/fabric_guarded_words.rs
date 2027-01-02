//! Compare two-state combinational covers independently of the interpreter.
//! Only the input/output and two-input LUT modes of the public sample matter.
use num_bigint::BigUint;
use xumi::fabric::{description::compile, synth::alternatives, Circuit};

fn covers(source: &str) -> Vec<(String, Circuit)> {
    let device = compile(include_str!(
        "../experiments/stage184/description/device.toml"
    ))
    .unwrap();
    let design = xumi::compile("payload.xum", source, &Default::default()).unwrap();
    let result = alternatives(&design, &device.device).unwrap();
    assert!(
        !result[0].0.contains("guarded"),
        "keep the original cover first"
    );
    result
}

fn index(name: &str) -> u64 {
    name.split_once('[')
        .unwrap()
        .1
        .strip_suffix(']')
        .unwrap()
        .parse()
        .unwrap()
}

fn sample(c: &Circuit, x: &BigUint, y: &BigUint) -> BigUint {
    let mut nets = vec![None; c.cells.len()];
    for cell in &c.cells {
        let value = match cell.kind.as_str() {
            "input" => {
                let data = match cell.name.split_once('[').unwrap().0 {
                    "x" => x,
                    "y" => y,
                    other => panic!("unexpected input {other}"),
                };
                data.bit(index(&cell.name))
            }
            "output" => continue,
            "lut" => {
                let row = cell.inputs.iter().fold(0, |address, (pin, &net)| {
                    let shift: usize = pin.strip_prefix('I').unwrap().parse().unwrap();
                    let bit: bool = nets[net].expect("undriven input");
                    address | (usize::from(bit) << shift)
                });
                assert!(cell.params[row] <= 1);
                cell.params[row] != 0
            }
            other => panic!("unexpected cell {other}"),
        };
        assert!(nets[cell.outputs["O"]].replace(value).is_none());
    }
    let mut q = BigUint::default();
    for output in c.cells.iter().filter(|cell| cell.kind == "output") {
        q.set_bit(
            index(&output.name),
            nets[output.inputs["I"]].expect("undriven output"),
        );
    }
    q
}

fn direct(c: &Circuit, bit: u64) -> bool {
    let port = |name: String| c.cells.iter().find(|cell| cell.name == name).unwrap();
    port(format!("x[{bit}]")).outputs["O"] == port(format!("q[{bit}]")).inputs["I"]
}

#[test]
fn payload_identity_and_reversed_comparison_keep_the_high_bit() {
    let bit = |i: usize| BigUint::from(1u8) << i;
    let key = bit(128) | bit(64) | bit(5) | bit(0);
    let mask = bit(128) | bit(63) | bit(1);
    let mut probes = vec![
        BigUint::default(),
        &key ^ bit(128),
        bit(129) - 1u8,
        key.clone(),
    ];
    for i in 0..129 {
        probes.push(bit(i));
        probes.push(&key ^ bit(i));
    }
    let zero = BigUint::default();
    let encoded = &key ^ &mask;
    let changed = &encoded ^ bit(128);
    for (identity, code) in [
        (true, &key),
        (false, &encoded),
        (false, &changed),
        (false, &encoded),
    ] {
        let expr = if identity {
            format!("x == {key} ? {code} : x")
        } else {
            format!("{key} != x ? (x ^ {mask}) : {code}")
        };
        let source =
            format!("module payload(in x:uint[129], out q:uint[129]) {{ drive q = {expr} }}");
        let candidates = covers(&source);
        for (name, c) in &candidates {
            for x in &probes {
                let want = if x == &key {
                    code.clone()
                } else if identity {
                    x.clone()
                } else {
                    x ^ &mask
                };
                assert_eq!(sample(c, x, &zero), want, "{name}: {expr} x={x}");
            }
        }
        if code == &changed {
            // Bypassing the exceptional branch would silently flip bit 128 at the key.
            assert_ne!(sample(&candidates[0].1, &key, &zero), encoded);
            continue;
        }
        let (_, bypass) = candidates
            .iter()
            .find(|(name, c)| {
                name.contains("guarded")
                    && c.cells.iter().filter(|cell| cell.kind == "lut").count()
                        == if identity { 0 } else { 3 }
            })
            .expect("only the three mask inversions, or no gates on identity");
        for i in 0..129 {
            assert_eq!(
                direct(bypass, i),
                identity || !mask.bit(i),
                "{expr}, bit {i}"
            );
        }
    }
}

#[test]
fn a_subword_match_does_not_bind_other_lanes_or_inputs() {
    for guard in [
        "slice(x,3,0) == 5",
        "slice(x,7,4) == 5",
        "(slice(x,3,0) == 5) | (slice(x,3,0) == 10)",
        "y == 5",
    ] {
        let source = format!(
            "module tag(in x:uint[8], in y:uint[8], out q:uint[8]) {{ drive q = {guard} ? 5 : x }}"
        );
        let candidates = covers(&source);
        for (name, c) in &candidates {
            let end = if guard == "y == 5" { 255 } else { 0 };
            for y in 0u8..=end {
                for x in 0u8..=255 {
                    let hit = match guard {
                        "slice(x,3,0) == 5" => x & 15 == 5,
                        "slice(x,7,4) == 5" => x >> 4 == 5,
                        "y == 5" => y == 5,
                        _ => matches!(x & 15, 5 | 10),
                    };
                    let want = if hit { 5 } else { x };
                    assert_eq!(
                        sample(c, &x.into(), &y.into()),
                        BigUint::from(want),
                        "{name}: {guard} x={x}, y={y}"
                    );
                }
            }
        }
        if guard == "slice(x,3,0) == 5" {
            assert!(candidates.iter().any(
                |(name, c)| name.contains("guarded") && (0..8).all(|i| direct(c, i) == (i < 4))
            ));
        }
    }
}
