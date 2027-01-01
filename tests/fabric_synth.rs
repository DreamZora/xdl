//! Execute the mapped cells, not the compiler's graph or simulator. These are
//! technology-mapping checks; the fixture supplies modes, not a routable die.
use std::collections::{BTreeMap, HashSet};
use xumi::{
    fabric::{synth::synthesize, Cell, Circuit, Device, Site},
    ir::Design,
    project::Project,
};

const OLD: &str = "ram_old_256x16";
const THREE: &str = "ram_old_3x1";
const ONE: &str = "ram_old_1x1";
const FALL: &str = "ram_fall_256x16";
const HOLD: &str = "ram_hold_2048x10";
const COUNTER: &str = include_str!("../experiments/stage181/pulse_count.xum");
const BANK: &str = include_str!("../experiments/stage181/masked_bank.xum");
const BANK_IMAGE: &str = include_str!("../experiments/stage181/table.hex");
const WORDS: &str = include_str!("../experiments/stage36a/data.hex");

fn device(k: usize, macros: &[&str]) -> Device {
    let sites = ["clock", "input", "output", "lut", "dff"]
        .into_iter()
        .chain(macros.iter().copied())
        .map(|kind| Site {
            name: kind.into(),
            kind: kind.into(),
            ..Site::default()
        })
        .collect();
    Device {
        schema: 1,
        switches_sha256: String::new(),
        timing: Default::default(),
        part: "logic".into(),
        package: "fixture".into(),
        revision: "1".into(),
        lut_inputs: k,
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

fn compile(text: &str) -> Design {
    xumi::compile("top.xum", text, &Default::default()).unwrap()
}

fn with_image(text: &str, image: &str) -> Design {
    Project::default()
        .build_with_images(
            &BTreeMap::from([("top.xum".into(), text.into())]),
            "top.xum",
            &Default::default(),
            &[],
            &BTreeMap::from([("DATA".into(), image.into())]),
        )
        .unwrap()
        .simulation_design()
        .unwrap()
}

fn value(bits: &[u8]) -> u32 {
    bits.iter().rev().fold(0, |v, &b| v * 2 + u32::from(b))
}

fn read(v: &[u8], cell: &Cell, prefix: &str, width: usize) -> u32 {
    (0..width).rev().fold(0, |word, i| {
        word * 2 + u32::from(v[cell.inputs[&format!("{prefix}{i}")]])
    })
}

fn drive(v: &mut [u8], cell: &Cell, word: u32) {
    for (port, &net) in &cell.outputs {
        let bit: usize = port.strip_prefix('Q').unwrap().parse().unwrap();
        v[net] = ((word >> bit) & 1) as u8;
    }
}

fn port(name: &str) -> (&str, usize) {
    match name.split_once('[') {
        None => (name, 0),
        Some((word, index)) => (word, index.trim_end_matches(']').parse().unwrap()),
    }
}

struct Model {
    cells: Vec<Cell>,
    values: Vec<u8>,
    words: Vec<u32>,
    falling_writes: usize,
}

impl Model {
    fn new(design: &Design, device: &Device) -> Self {
        let Circuit { cells } = synthesize(design, device).unwrap();
        let mut words = vec![];
        let mut drivers = HashSet::new();
        let loads: HashSet<_> = cells
            .iter()
            .flat_map(|c| c.inputs.values().copied())
            .collect();
        for c in &cells {
            for &net in c.outputs.values() {
                assert!(drivers.insert(net), "multiple drivers of {net}");
            }
            match c.kind.as_str() {
                "lut" => {
                    assert!(loads.contains(&c.outputs["O"]), "dead LUT: {}", c.name);
                    let arity = c.inputs.len();
                    assert!(arity <= device.lut_inputs);
                    assert_eq!(c.inputs.values().collect::<HashSet<_>>().len(), arity);
                    assert_eq!(c.params.len(), 1 << device.lut_inputs);
                    for (i, &bit) in c.params.iter().enumerate() {
                        assert!(bit <= 1);
                        assert_eq!(bit, c.params[i % (1 << arity)]);
                    }
                }
                OLD | FALL | HOLD | THREE | ONE => {
                    assert!(words.is_empty(), "one bank expected");
                    let (depth, width) = match c.kind.as_str() {
                        HOLD => (2048, 10),
                        THREE => (3, 1),
                        ONE => (1, 1),
                        _ => (256, 16),
                    };
                    assert_eq!(c.params.len(), depth * width);
                    words = c.params.chunks_exact(width).map(value).collect();
                }
                "clock" | "input" | "output" | "dff" | "umul_8x8" => (),
                kind => panic!("unmodeled cell {kind}"),
            }
        }
        assert!(loads.is_subset(&drivers), "undriven input");
        // Nonzero power-up values force the first synchronous reset to matter.
        let values = vec![1; *drivers.iter().max().unwrap() + 1];
        let (mut ordered, mut rest): (Vec<_>, Vec<_>) = cells
            .into_iter()
            .partition(|c| !matches!(c.kind.as_str(), "lut" | "umul_8x8"));
        let mut live: HashSet<_> = ordered
            .iter()
            .flat_map(|c| c.outputs.values().copied())
            .collect();
        while !rest.is_empty() {
            let (ready, wait): (Vec<_>, Vec<_>) = rest
                .into_iter()
                .partition(|c| c.inputs.values().all(|n| live.contains(n)));
            assert!(!ready.is_empty(), "combinational cycle");
            live.extend(ready.iter().flat_map(|c| c.outputs.values().copied()));
            ordered.extend(ready);
            rest = wait;
        }
        Self {
            cells: ordered,
            values,
            words,
            falling_writes: 0,
        }
    }

    fn count(&self, kind: &str) -> usize {
        self.cells.iter().filter(|c| c.kind == kind).count()
    }

    fn settle(&mut self) {
        let v = &mut self.values;
        for c in &self.cells {
            match c.kind.as_str() {
                "lut" => {
                    let index = read(v, c, "I", c.inputs.len());
                    v[c.outputs["O"]] = c.params[index as usize];
                }
                "umul_8x8" => {
                    let product = read(v, c, "A", 8) * read(v, c, "B", 8);
                    drive(v, c, product);
                }
                _ => (),
            }
        }
    }

    // A clock flag denotes one rising edge; all inputs settle before sampling.
    fn tick(&mut self, pins: &[(&str, u32)]) -> BTreeMap<String, u32> {
        self.edge(pins, false)
    }

    fn edge(&mut self, pins: &[(&str, u32)], falling: bool) -> BTreeMap<String, u32> {
        for c in &self.cells {
            if matches!(c.kind.as_str(), "input" | "clock") {
                let (pin, i) = port(&c.name);
                let &(_, data) = pins.iter().find(|&&(name, _)| name == pin).unwrap();
                self.values[c.outputs["O"]] = ((data >> i) & 1) as u8;
            }
        }
        self.settle();
        let v = &self.values;
        let mut next = v.clone();
        for c in &self.cells {
            let active = |p: &str| v[c.inputs[p]] == 1;
            match c.kind.as_str() {
                "dff" if !falling && active("CLK") => next[c.outputs["Q"]] = v[c.inputs["D"]],
                OLD | FALL | THREE | ONE => {
                    let (bits, width) = match c.kind.as_str() {
                        THREE => (2, 1),
                        ONE => (1, 1),
                        _ => (8, 16),
                    };
                    if !falling && active("RCLK") && active("RE") {
                        drive(&mut next, c, self.words[read(v, c, "R", bits) as usize]);
                    }
                    if (c.kind == FALL) == falling && active("WCLK") && active("WE") {
                        self.falling_writes += usize::from(falling);
                        let a = read(v, c, "W", bits) as usize;
                        let keep = read(v, c, "N", width);
                        self.words[a] = (self.words[a] & keep) | (read(v, c, "D", width) & !keep);
                    }
                }
                HOLD if !falling && active("CLK") && active("EN") => {
                    let a = read(v, c, "A", 11) as usize;
                    if active("WE") {
                        let mask = read(v, c, "M", 10);
                        self.words[a] = (self.words[a] & !mask) | (read(v, c, "D", 10) & mask);
                    } else {
                        drive(&mut next, c, self.words[a]);
                    }
                }
                _ => (),
            }
        }
        self.values = next;
        self.settle();
        let mut outputs = BTreeMap::new();
        for c in &self.cells {
            if c.kind == "output" {
                let (name, i) = port(&c.name);
                *outputs.entry(name.to_owned()).or_default() |=
                    u32::from(self.values[c.inputs["I"]]) << i;
            }
        }
        outputs
    }
}

#[test]
fn lut_index_order_and_full_carry_are_independent_of_site_arity() {
    let d = compile(
        "module select_add(in a:uint[3], in b:uint[3], in sel:bit,
        out y:uint[4], out less:bit, out one:bit) {
        let unused = a ^ b
        drive y = sel ? (a +& b) : cat(as_sint(a) < as_sint(b),a)
        drive less = as_sint(a) < as_sint(b)
        drive one = 1
    }",
    );
    for k in [2, 4] {
        let mut m = Model::new(&d, &device(k, &[]));
        assert_eq!(m.count("dff"), 0);
        for a in 0..8 {
            for b in 0..8 {
                for sel in [0, 1] {
                    let result = m.tick(&[("a", a), ("b", b), ("sel", sel)]);
                    let less = u32::from((a ^ 4) < (b ^ 4));
                    assert_eq!(result["y"], if sel == 1 { a + b } else { 8 * less + a });
                    assert_eq!(result["less"], less);
                    assert_eq!(result["one"], 1);
                }
            }
        }
    }
}

#[test]
fn enable_reset_wrap_and_absent_edge() {
    for k in [2, 4] {
        let device = device(k, &[]);
        let bad = compile(&COUNTER.replace("rising", "falling"));
        assert!(synthesize(&bad, &device).is_err());
        let mut m = Model::new(&compile(COUNTER), &device);
        assert_eq!(m.count("clock"), 1);
        assert_eq!(m.count("dff"), 4);
        let mut edge = |clk, rst, en| m.tick(&[("clk", clk), ("rst", rst), ("en", en)])["q"];
        assert_eq!(edge(1, 1, 1), 0);
        for i in 1..=15 {
            assert_eq!(edge(1, 0, 1), i);
        }
        assert_eq!(edge(0, 1, 1), 15);
        assert_eq!(edge(1, 0, 0), 15);
        assert_eq!(edge(1, 0, 1), 0);
        assert_eq!(edge(1, 0, 1), 1);
        assert_eq!(edge(1, 1, 1), 0);
    }
}

#[test]
fn specialization_shares_only_combinational_logic() {
    let sources = BTreeMap::from([
        (
            "top.xum".into(),
            include_str!("../examples/mapping/TraceTop.xum").into(),
        ),
        (
            "lane.xum".into(),
            include_str!("../examples/mapping/TraceLane.xum").into(),
        ),
    ]);
    let mut project = Project::default();
    for step in [1u32, 7] {
        let parameters = BTreeMap::from([("RIGHT_STEP".into(), step.into())]);
        let build = project.build(&sources, "top.xum", &parameters).unwrap();
        let mut m = Model::new(&build.simulation_design().unwrap(), &device(4, &[]));
        assert_eq!(m.count("dff"), 16);
        let drivers: BTreeMap<_, _> = m
            .cells
            .iter()
            .filter(|c| c.kind == "output")
            .map(|c| (c.name.clone(), c.inputs["I"]))
            .collect();
        for lane in ["a", "b"] {
            for i in 0..8 {
                assert_eq!(
                    drivers[&format!("{lane}[{i}]")],
                    drivers[&format!("copy_{lane}[{i}]")]
                );
            }
        }
        for t in 0..40 {
            let y = m.tick(&[
                ("clk", 1),
                ("rst", u32::from(t == 0)),
                ("data_a", 241),
                ("data_b", 17),
            ]);
            assert_eq!(y["a"], (t + 241) & 255);
            assert_eq!(y["b"], (t * step + 17) & 255);
        }
    }
}

#[test]
fn active_low_masks_bypass_and_read_recovery() {
    let d = with_image(include_str!("../experiments/stage39b/Manual.xum"), WORDS);
    let mut m = Model::new(&d, &device(4, &[OLD]));
    assert_eq!(m.count(OLD), 1);
    for (a, &word) in m.words.iter().enumerate() {
        assert_eq!(word, (a as u32 * 0x9e37 + 0x5a91) & 0xffff, "word {a}");
    }
    for (rst, re, ra, we, wa, data, mask, q, delayed) in [
        (1, 1, 0, 1, 0, 0, 0xffff, 0, 0),
        (0, 1, 255, 0, 0, 0, 0, 0xf35a, 0),
        (0, 1, 255, 1, 255, 1, 0x8001, 0x735b, 0xf35a),
        (0, 0, 0, 1, 255, 0x0a50, 0x0ff0, 0x735b, 0x735b),
        (0, 1, 0, 1, 255, 0x8000, 0x8000, 0x5a91, 0x735b),
        (0, 1, 255, 0, 0, 0, 0, 0xfa5b, 0x5a91),
        (1, 1, 255, 1, 255, 0, 0xffff, 0, 0),
        (0, 0, 255, 0, 0, 0, 0, 0, 0),
        (0, 1, 255, 0, 0, 0, 0, 0xfa5b, 0),
    ] {
        let y = m.tick(&[
            ("clk", 1),
            ("rst", rst),
            ("re", re),
            ("raddr", ra),
            ("we", we),
            ("waddr", wa),
            ("wdata", data),
            ("mask", mask),
        ]);
        assert_eq!((y["q"], y["delayed"]), (q, delayed));
    }
}

#[test]
fn hold_mode_requires_exclusive_access_and_preserves_the_last_word() {
    let device = device(2, &[HOLD]);
    let collision = with_image(&BANK.replace("re & !we", "re"), BANK_IMAGE);
    assert!(synthesize(&collision, &device).is_err());
    let changed = format!(
        "{}18e\n",
        BANK_IMAGE.trim_end().strip_suffix("38e").unwrap()
    );
    for (image, last) in [(BANK_IMAGE, 0x38e), (changed.as_str(), 0x18e)] {
        let mut m = Model::new(&with_image(BANK, image), &device);
        assert_eq!(m.count(HOLD), 1);
        for (a, &word) in m.words.iter().enumerate() {
            let expected = if a == 2047 {
                last
            } else {
                (a as u32 * 137 + 23) & 1023
            };
            assert_eq!(word, expected, "word {a}");
        }
        for (rst, re, we, addr, data, mask, q, prev) in [
            (1, 1, 1, 2047, 0, 0x3ff, 0, 0),
            (0, 1, 0, 2047, 0, 0, last, 0),
            (0, 1, 0, 0, 0, 0, 23, last),
            (0, 1, 1, 2047, 1, 0x201, 23, 23),
            (0, 0, 0, 1, 0, 0, 23, 23),
            (0, 1, 0, 2047, 0, 0, 0x18f, 23),
            (1, 0, 1, 2047, 0, 0x3ff, 0, 0),
            (0, 1, 0, 2047, 0, 0, 0x18f, 0),
        ] {
            let y = m.tick(&[
                ("clk", 1),
                ("rst", rst),
                ("re", re),
                ("we", we),
                ("addr", addr),
                ("data", data),
                ("mask", mask),
            ]);
            assert_eq!((y["q"], y["prev"]), (q, prev));
        }
    }
}

#[cfg(feature = "full-product")]
#[test]
fn product_sees_the_previous_pair_and_only_probe_edges_move_the_synchronizer() {
    let d = with_image(include_str!("../experiments/stage154/lookup.xum"), WORDS);
    let mut m = Model::new(&d, &device(4, &[OLD, "umul_8x8"]));
    assert_eq!(m.count(OLD), 1);
    assert_eq!(m.count("clock"), 2);
    assert_eq!(m.count("umul_8x8"), 1);
    let first = 0x5a * 0x91;
    let second = 0xf8 * 0xc8;
    for (clk, probe, rst, clear, step, we, product, seen) in [
        (1, 1, 1, 1, 1, 0, 0, 0),
        (1, 0, 0, 0, 1, 0, 0, 0),
        (1, 1, 0, 0, 1, 1, first, 0), // read 0xf8c8, store 0x0124
        (0, 1, 0, 0, 0, 0, first, 0),
        (1, 1, 0, 0, 0, 0, second, 0),
        (1, 0, 0, 0, 0, 0, second, 0),
        (0, 1, 0, 0, 0, 0, second, 1),
        (1, 0, 1, 0, 0, 0, 0, 1),
        (1, 1, 0, 1, 1, 0, 0, 0),
        (1, 0, 0, 0, 1, 0, first, 0),
        (1, 1, 0, 0, 0, 0, 0x24, 0),
    ] {
        let y = m.tick(&[
            ("clk", clk),
            ("probe", probe),
            ("rst", rst),
            ("clear", clear),
            ("step_in", step),
            ("we", we),
            ("data", 0x24),
        ]);
        assert_eq!((y["product"], y["seen"]), (product, seen));
    }
}

#[test]
fn opposite_edge_captures_a_whole_transaction_and_returns_the_old_word() {
    let source = "module split_edge(in clk:clock, in rst:bit, in re:bit, in we:bit,
        in addr:uint[8], in data:uint[16], in mask:uint[16], out q:uint[16]) {
        sync rising(clk) reset high(rst) {
            ram cells:uint[16] depth 256 init DATA
            port saved = read_old(cells, addr, re)
            write cells(addr, data, we, mask)
            drive q=saved
        }
    }";
    let original = with_image(source, WORDS);
    let direct = Model::new(&original, &device(4, &[FALL, OLD]));
    assert_eq!(direct.count(OLD), 1);
    let mut m = Model::new(&original, &device(4, &[FALL]));
    assert_eq!(m.count(FALL), 1);
    assert_eq!(m.count("dff"), direct.count("dff") + 41);
    let whole = with_image(&source.replace("we, mask)", "we)"), WORDS);
    let plain = Model::new(&whole, &device(4, &[FALL]));
    assert_eq!(plain.count("dff"), direct.count("dff") + 25);

    // Starting from a low clock, each nonzero clk flag denotes a single
    // edge in the indicated direction. Zero means inputs changed only.
    let mut expected = m.words.clone();
    let mut captured = None;
    assert_eq!(expected[255], 0xf35a);
    assert_eq!(expected[0], 0x5a91);
    // falling, clock, reset, read, write, address, data, mask, visible, write count
    for (fall, clk, rst, re, we, addr, data, mask, q, count) in [
        (false, 1, 1, 1, 1, 0, 0, 0xffff, 0, 0),
        (true, 1, 0, 1, 1, 0, 0, 0xffff, 0, 0),
        (false, 1, 0, 1, 1, 255, 1, 0x8001, 0xf35a, 0),
        (false, 0, 1, 0, 0, 0, 0xaaaa, 0xffff, 0xf35a, 0),
        (true, 1, 1, 0, 0, 0, 0xaaaa, 0xffff, 0xf35a, 1),
        (true, 0, 0, 1, 1, 0, 0, 0xffff, 0xf35a, 1),
        (false, 1, 0, 1, 0, 255, 0, 0xffff, 0x735b, 1),
        (true, 1, 0, 1, 1, 255, 0, 0xffff, 0x735b, 1),
        (false, 1, 0, 0, 1, 0, 0x80, 0xff, 0x735b, 1),
        (true, 1, 0, 1, 0, 255, 0, 0, 0x735b, 2),
        (false, 1, 1, 1, 1, 0, 0, 0xffff, 0, 2),
        (true, 1, 0, 1, 1, 0, 0, 0xffff, 0, 2),
        (false, 1, 0, 1, 0, 0, 0, 0, 0x5a80, 2),
    ] {
        let result = m.edge(
            &[
                ("clk", clk),
                ("rst", rst),
                ("re", re),
                ("we", we),
                ("addr", addr),
                ("data", data),
                ("mask", mask),
            ],
            fall,
        );
        let cell = m.cells.iter().find(|c| c.kind == FALL).unwrap();
        let read_pin = |key| read(&m.values, cell, key, 16);
        let enabled = m.values[cell.inputs["WE"]] != 0;
        // Write permission lasts through the falling edge, including when
        // reset was asserted only after acceptance at the rising edge.
        if !fall && clk == 1 {
            captured = (rst == 0 && we == 1).then_some((addr, data, !mask & 0xffff));
        }
        assert_eq!(enabled, captured.is_some());
        if let Some(request) = captured {
            assert_eq!(
                (read(&m.values, cell, "W", 8), read_pin("D"), read_pin("N")),
                request
            );
        }
        assert_eq!(result["q"], q);
        assert_eq!(m.falling_writes, count);
        if count >= 1 {
            expected[255] = 0x735b;
        }
        if count == 2 {
            expected[0] = 0x5a80;
        }
        assert_eq!(m.words, expected);
    }
}

#[test]
fn spare_addresses_never_reach_the_array_and_clear_only_on_enabled_reads() {
    for (depth, bits, kind) in [(3, 2, THREE), (1, 1, ONE)] {
        for reset in ["none", "sync high(rst)"] {
            let source = format!("module spare(in clk:clock, in rst:reset, in we:bit @d, in re:bit @d,
                    in ra:uint[{bits}] @d, in wa:uint[{bits}] @d, in data:uint[1] @d, out q:uint[1] @d) {{
                domain d = rising(clk) reset {reset}
                sync d {{
                    ram cells:uint[1] depth {depth} init DATA
                    port saved = read_old(cells, ra, re)
                    write cells(wa, data, we)
                    drive q=saved
                }}
            }}");
            let d = with_image(&source, &"1\n".repeat(depth as usize));
            let mut m = Model::new(&d, &device(2, &[kind]));
            let last = depth - 1;
            for (re, ra, we, wa, data, q, stored) in [
                (1, depth, 0, 0, 1, 0, 1),
                (0, last, 1, depth, 0, 0, 1),
                (1, last, 1, depth, 0, 1, 1),
                (0, depth, 0, last, 0, 1, 1),
                (1, depth, 1, last, 0, 0, 0),
                (1, last, 1, last, 1, 0, 1),
                (1, last, 0, depth, 0, 1, 1),
            ] {
                let out = m.tick(&[
                    ("clk", 1),
                    ("rst", 0),
                    ("re", re),
                    ("ra", ra),
                    ("we", we),
                    ("wa", wa),
                    ("data", data),
                ]);
                assert_eq!(out["q"], q);
                assert_eq!(m.words[last as usize], stored);
            }
            if reset != "none" {
                let out = m.tick(&[
                    ("clk", 1),
                    ("rst", 1),
                    ("re", 1),
                    ("ra", last),
                    ("we", 1),
                    ("wa", last),
                    ("data", 0),
                ]);
                assert_eq!(out["q"], 0);
                assert_eq!(m.words[last as usize], 1);
            }
        }
    }
}
