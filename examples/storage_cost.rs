//! Paired, checked implicit-edge RAM replay. Run in release mode without features.
//! stdout is raw CSV. Percentiles and plan details go to stderr.
use num_bigint::BigUint;
use std::{collections::BTreeMap, time::Instant};
use xumi::{
    project::{Build, Project},
    sim::{Interpreter, SimulationPlan, Values},
};

const DEPTH: usize = 256;
const WARMUP: usize = 1 + DEPTH;
const ROUNDS: usize = 101;

fn build(image: bool) -> Build {
    let mut source = include_str!("storage/ram.xum").to_owned();
    let mut images = BTreeMap::new();
    if image {
        let decl = "ram cells: uint[W] depth D";
        assert_eq!(source.matches(decl).count(), 1);
        source = source.replace(decl, &format!("{decl} init DATA"));
        images.insert("DATA".into(), "00000000\n".repeat(DEPTH));
    }
    let params = [("W".into(), 32u32.into()), ("D".into(), DEPTH.into())].into();
    Project::default()
        .build_with_images(
            &[("ram.xum".into(), source)].into(),
            "ram.xum",
            &params,
            &[],
            &images,
        )
        .unwrap()
}

#[derive(Debug, Default, PartialEq)]
struct Output {
    has_before: bool,
    before: [BigUint; 1],
    after: [BigUint; 1],
}

struct Edge {
    inputs: Values,
    expected: Output,
}

fn trace(cycles: usize) -> Vec<Edge> {
    // A word is absent until the first full write. The model cannot read
    // an unwritten word or silently supply a zero for masked-off bits.
    let mut cells = [None; DEPTH];
    let mut q = None;
    let mut seed = 0x81f1_92abu32;
    let mut random = || {
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        seed
    };
    (0..WARMUP + cycles + DEPTH)
        .map(|i| {
            let (rst, re, ra, we, wa, data, mask) = if i == 0 {
                (true, false, 0, false, 0, 0, 0)
            } else if i < WARMUP {
                (false, false, 0, true, i - 1, random(), u32::MAX)
            } else if i < WARMUP + cycles {
                let t = i - WARMUP;
                let ra = random() as usize % DEPTH;
                let wa = if t.is_multiple_of(3) {
                    ra
                } else {
                    random() as usize % DEPTH
                };
                let mask = [0, u32::MAX, 0x5555_5555, random()][t % 4];
                (
                    t % 4096 == 2048,
                    !t.is_multiple_of(11),
                    ra,
                    !t.is_multiple_of(5),
                    wa,
                    random(),
                    mask,
                )
            } else {
                // Check every final word, including the last masked update.
                (false, true, i - WARMUP - cycles, false, 0, 0, 0)
            };
            let old = q;
            if rst {
                q = Some(0u32);
            } else {
                if re {
                    q = Some(cells[ra].expect("read before full write"));
                }
                if we {
                    cells[wa] = Some(if mask == u32::MAX {
                        data
                    } else {
                        (cells[wa].expect("partial write before full write") & !mask)
                            | (data & mask)
                    });
                }
            }
            Edge {
                inputs: [
                    ("rst", u32::from(rst)),
                    ("re", u32::from(re)),
                    ("raddr", ra as u32),
                    ("we", u32::from(we)),
                    ("waddr", wa as u32),
                    ("wdata", data),
                    ("mask", mask),
                ]
                .into_iter()
                .map(|(name, value)| (name.into(), value.into()))
                .collect(),
                expected: Output {
                    has_before: old.is_some(),
                    before: [old.unwrap_or_default().into()],
                    after: [q.unwrap().into()],
                },
            }
        })
        .collect()
}

fn checked_batch(sim: &mut Interpreter<'_>, edges: &[Edge], offset: usize) -> u128 {
    let mut outputs: Vec<_> = edges.iter().map(|_| Output::default()).collect();
    let start = Instant::now();
    for (i, (edge, out)) in edges.iter().zip(&mut outputs).enumerate() {
        out.has_before = sim
            .step_into(&edge.inputs, &mut out.before, &mut out.after)
            .unwrap_or_else(|e| panic!("edge {}: {e:?}", offset + i + 1));
    }
    let ns = start.elapsed().as_nanos();
    for (i, (edge, out)) in edges.iter().zip(outputs).enumerate() {
        assert_eq!(out, edge.expected, "q at edge {}", offset + i + 1);
    }
    ns
}

fn replay(plan: &SimulationPlan, tracked: bool, edges: &[Edge]) -> u128 {
    let mut sim = plan.interpreter().unwrap();
    assert_eq!(sim.tracks_unknown(), tracked);
    let (setup, known) = edges.split_at(WARMUP);
    checked_batch(&mut sim, setup, 0);
    assert_eq!(sim.tracks_unknown(), tracked);
    let ns = checked_batch(&mut sim, known, WARMUP);
    assert_eq!(sim.tracks_unknown(), tracked);
    ns
}

fn percentiles(label: &str, mut samples: Vec<i128>) {
    samples.sort_unstable();
    let rank = |p: usize| samples[(samples.len() * p).div_ceil(100) - 1];
    eprintln!("{label} ns: P50={} P95={}", rank(50), rank(95));
}

fn measure(rounds: usize, cycles: usize) {
    let (image, bare) = (build(true), build(false));
    let a = image.simulation_plan().unwrap();
    let b = bare.simulation_plan().unwrap();
    let shape =
        |sim: Interpreter<'_>| (sim.arithmetic(), sim.slot_count(), sim.instruction_count());
    let info = shape(a.interpreter().unwrap());
    assert_eq!(info, shape(b.interpreter().unwrap()));
    let edges = trace(cycles);
    eprintln!(
        "{} {} slots {} instructions, {} timed edges",
        info.0,
        info.1,
        info.2,
        edges.len() - WARMUP
    );
    let with_image = || replay(a, false, &edges);
    let without_image = || replay(b, true, &edges);
    with_image();
    without_image();
    let mut pairs = Vec::with_capacity(rounds);
    for i in 0..rounds {
        pairs.push(if i % 2 == 0 {
            ("image", with_image(), without_image())
        } else {
            let t = without_image();
            ("bare", with_image(), t)
        });
    }
    println!("round,first,image_untracked_ns,bare_tracked_ns");
    for (i, (first, image, bare)) in pairs.iter().enumerate() {
        println!("{},{first},{image},{bare}", i + 1);
    }
    percentiles("image", pairs.iter().map(|p| p.1 as i128).collect());
    percentiles("bare", pairs.iter().map(|p| p.2 as i128).collect());
    percentiles(
        "bare - image",
        pairs.iter().map(|p| p.2 as i128 - p.1 as i128).collect(),
    );
}

fn main() {
    measure(ROUNDS, 16384);
}

#[test]
fn initialized_and_prefilled_ram_match_before_and_after_every_edge() {
    measure(2, 512);
}
