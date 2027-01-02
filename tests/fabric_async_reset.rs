//! Execute the mapped flops and their actual input cones, not the source
//! simulator. A separate two-byte readback checks the physical connections.
use std::{collections::BTreeMap, fs, process::Command};
use xumi::{
    fabric::{description, synth::synthesize, Circuit, Device, Net},
    ir::Design,
    project::Project,
};

const DEVICE: &str = include_str!("../experiments/stage190/reset/device.toml");
const PINS: &str = include_str!("../experiments/stage190/reset/pins.json");
const TOP: &str = include_str!("../experiments/stage190/reset/toggle.xum");
const BLINK: &str = include_str!("../experiments/stage194/eg4/yadan_blink.xum");
const MONITOR: &str = include_str!("../experiments/stage194/eg4/yadan_monitor.xum");
const TX: &str = include_str!("../examples/r8/SerialTx.xum");
const BRIDGE: &str = include_str!("../examples/storage/event.xum");

fn design(source: &str) -> Design {
    xumi::compile("top.xum", source, &Default::default()).unwrap()
}

#[test]
fn require_exact_declared_control_and_keep_schema_one_closed() {
    let target = design(TOP);
    let device = description::compile(DEVICE).unwrap();
    assert_eq!(
        device.bindings["modes"]["clear"]["ports"],
        serde_json::json!({"D":"CLK", "CLK":"trigger", "Q":"ARST", "ARST":"Q"})
    );
    let mut legacy = device.device;
    legacy.schema = 1;
    let err = synthesize(&target, &legacy).unwrap_err();
    assert!(err.contains("synchronous or no reset"), "{err}");

    for (from, to, error) in [
        (", force=\"button\"", "", "missing pin"),
        ("pin=\"force\"", "pin=\"sample\"", "duplicate pin"),
        ("active_high=false, ", "", "active_high"),
        (", value=true}", "}", "value"),
        ("edge = \"rising\"", "edge = \"both\"", "edge"),
    ] {
        let text = DEVICE.replacen(from, to, 1);
        let err = description::compile(&text).unwrap_err();
        assert!(err.contains(error), "{err}");
    }
    for (from, to, missing) in [
        ("active_high=false", "active_high=true", "adff_low_1"),
        ("value=true}", "value=false}", "adff_low_1"),
        ("value=false}", "value=true}", "adff_high_0"),
    ] {
        let text = DEVICE.replacen(from, to, 1);
        let device = description::compile(&text).unwrap().device;
        let err = synthesize(&target, &device).unwrap_err();
        assert!(err.contains(missing), "{err}");
    }
    let device = description::compile(DEVICE).unwrap().device;
    let err = synthesize(&design(&TOP.replace("rising", "falling")), &device).unwrap_err();
    assert!(err.contains("Falling"), "{err}");
    synthesize(&target, &device).unwrap();
}

// Each bit of a u64 is a separate experiment. This lets us check the full
// divider state space in debug builds without changing its parameters.
const HIGH: u64 = u64::MAX;

struct Flop {
    clock: Net,
    falling: bool,
    d: Net,
    q: Net,
    reset: Net,
    asserted: u64,
    value: u64,
    next: u64,
}

struct Table {
    x: Net,
    y: Net,
    out: Net,
    rows: [u64; 4],
}

struct Model {
    names: BTreeMap<String, Net>,
    wires: Vec<u64>,
    flops: Vec<Flop>,
    tables: Vec<Table>,
}

impl Model {
    fn new(design: &Design) -> Self {
        Self::with_device(design, DEVICE)
    }

    fn with_device(design: &Design, part: &str) -> Self {
        let device = description::compile(part).unwrap().device;
        Self::map(design, &device)
    }

    fn map(design: &Design, device: &Device) -> Self {
        let Circuit { cells } = synthesize(design, device).unwrap();
        let ground = cells.len();
        let mut wires = vec![0; ground + 1];
        let mut names = BTreeMap::new();
        let mut flops = vec![];
        let mut tables = vec![];
        for cell in cells {
            let net = match cell.kind.as_str() {
                "input" | "clock" | "truth:0" => cell.outputs["O"],
                "output" => cell.inputs["I"],
                "lut" => {
                    let out = cell.outputs["O"];
                    let rows: [u8; 4] = cell.params.try_into().unwrap();
                    tables.push(Table {
                        x: cell.inputs.get("I0").copied().unwrap_or(ground),
                        y: cell.inputs.get("I1").copied().unwrap_or(ground),
                        out,
                        rows: rows.map(|bit| HIGH * u64::from(bit)),
                    });
                    out
                }
                kind => {
                    let falling = kind.ends_with("_falling");
                    let kind = kind.strip_suffix("_falling").unwrap_or(kind);
                    let (asserted, value) = match kind {
                        "adff_low_0" => (0, 0),
                        "adff_low_1" => (0, HIGH),
                        "adff_high_0" => (HIGH, 0),
                        "adff_high_1" => (HIGH, HIGH),
                        _ => panic!("unmodeled cell: {kind}"),
                    };
                    let q = cell.outputs["Q"];
                    // A held stale value must not pass the first reset.
                    wires[q] = !value;
                    flops.push(Flop {
                        clock: cell.inputs["CLK"],
                        falling,
                        d: cell.inputs["D"],
                        q,
                        reset: cell.inputs["ARST"],
                        asserted,
                        value,
                        next: 0,
                    });
                    q
                }
            };
            names.insert(cell.name, net);
        }
        Self {
            names,
            wires,
            flops,
            tables,
        }
    }

    fn settle(&mut self) {
        for t in &self.tables {
            let x = self.wires[t.x];
            let y = self.wires[t.y];
            let [a, b, c, d] = t.rows;
            self.wires[t.out] = (!y & ((!x & a) | (x & b))) | (y & ((!x & c) | (x & d)));
        }
    }

    // An asynchronous output can in turn assert another reset with no
    // clock activity, in either storage order.
    fn drive_reset(&mut self, pin: &str, level: u64) {
        self.wires[self.names[pin]] = level;
        for _ in 0..=self.flops.len() {
            let mut changed = false;
            for f in &self.flops {
                if self.wires[f.reset] == f.asserted && self.wires[f.q] != f.value {
                    self.wires[f.q] = f.value;
                    changed = true;
                }
            }
            if !changed {
                return;
            }
        }
        panic!("reset cascade did not settle");
    }

    fn rise(&mut self, pin: &str) {
        self.edge(pin, false);
    }

    fn edge(&mut self, pin: &str, falling: bool) {
        self.settle();
        let clock = self.names[pin];
        for f in &mut self.flops {
            f.next = if self.wires[f.reset] == f.asserted {
                f.value
            } else if f.clock == clock && f.falling == falling {
                self.wires[f.d]
            } else {
                self.wires[f.q]
            };
        }
        for f in &self.flops {
            self.wires[f.q] = f.next;
        }
    }

    fn check_pair(&self, clock: &str, pin: &str) {
        let pair: Vec<_> = self
            .flops
            .iter()
            .filter(|f| f.clock == self.names[clock] && f.reset == self.names[pin])
            .collect();
        assert_eq!(pair.len(), 2);
        assert!(pair.iter().all(|f| f.asserted == 0 && f.value == HIGH));
        let (first, second) = if pair[0].q == pair[1].d {
            (pair[0], pair[1])
        } else {
            (pair[1], pair[0])
        };
        assert_eq!(first.q, second.d);
        for f in &self.flops {
            if f.clock == first.clock && f.reset != first.reset {
                assert_eq!((f.reset, f.asserted), (second.q, HIGH));
            }
        }
    }
}

#[test]
fn release_and_state_use_only_the_declared_falling_edge() {
    let top = design(&TOP.replace("rising", "falling"));
    let mut m = Model::with_device(&top, &DEVICE.replace("rising", "falling"));
    m.check_pair("clk", "rst_n");
    let q = m.names["q"];
    m.wires[m.names["en"]] = HIGH;
    for _ in 0..2 {
        m.drive_reset("rst_n", 0);
        assert_eq!(m.wires[q], 0);
        m.drive_reset("rst_n", HIGH);
        for value in [0, 0, HIGH] {
            m.rise("clk");
            assert_eq!(m.wires[q], 0);
            m.edge("clk", true);
            assert_eq!(m.wires[q], value);
        }
    }
}

#[test]
fn asynchronous_assertion_beats_hold_and_data_even_without_an_edge() {
    for (polarity, active) in [("low", 0), ("high", HIGH)] {
        for initial in [0, HIGH] {
            for (mode, wait) in [("async", 0usize), ("async_sync", 2)] {
                let bit = u8::from(initial == HIGH);
                let top = TOP
                    .replace("async_sync low", &format!("{mode} {polarity}"))
                    .replace("bit = 0", &format!("bit = {bit}"));
                let mut m = Model::new(&design(&top));
                assert_eq!(m.flops.len(), wait + 1);
                let q = m.names["q"];
                let en = m.names["en"];
                m.wires[en] = HIGH;
                m.drive_reset("rst_n", active);
                assert_eq!(m.wires[q], initial);
                m.rise("clk");
                assert_eq!(m.wires[q], initial);
                m.drive_reset("rst_n", !active);
                if wait != 0 {
                    m.rise("clk");
                    assert_eq!(m.wires[q], initial);
                    m.drive_reset("rst_n", active);
                    m.drive_reset("rst_n", !active);
                }
                for _ in 0..wait {
                    m.rise("clk");
                    assert_eq!(m.wires[q], initial);
                }
                m.rise("clk");
                assert_eq!(m.wires[q], !initial);
                m.wires[en] = 0;
                m.drive_reset("rst_n", active);
                assert_eq!(m.wires[q], initial);
                m.drive_reset("rst_n", !active);
                for _ in 0..=wait {
                    m.rise("clk");
                    assert_eq!(m.wires[q], initial);
                }
            }
        }
    }
}

#[test]
fn shared_button_releases_only_domains_with_two_real_edges() {
    let mut m = Model::new(&design(&BRIDGE.replace("falling", "rising")));
    m.check_pair("clk_src", "rst_n");
    m.check_pair("clk_dst", "rst_n");
    let ready = m.names["ready_in"];
    for _ in 0..2 {
        m.drive_reset("rst_n", 0);
        m.settle();
        assert_eq!(m.wires[ready], 0);
        m.drive_reset("rst_n", HIGH);
        for _ in 0..6 {
            m.rise("clk_src");
            m.settle();
            assert_eq!(m.wires[ready], 0);
        }
        m.rise("clk_dst");
        m.rise("clk_dst");
        m.rise("clk_src");
        m.settle();
        assert_eq!(m.wires[ready], 0);
        m.rise("clk_src");
        m.settle();
        assert_eq!(m.wires[ready], HIGH);
    }
}

#[test]
fn original_event_bridge_counts_falling_edges_only_in_the_destination() {
    let source = design(BRIDGE);
    let mut library = description::compile(DEVICE).unwrap().device;
    let other = description::compile(&DEVICE.replace("rising", "falling"))
        .unwrap()
        .device;
    library.sites.extend(
        other
            .sites
            .into_iter()
            .filter(|s| s.kind.ends_with("_falling")),
    );
    let mut m = Model::map(&source, &library);
    for f in &m.flops {
        assert_eq!(f.falling, f.clock == m.names["clk_dst"]);
    }
    m.check_pair("clk_src", "rst_n");
    m.check_pair("clk_dst", "rst_n");
    let ready = m.names["ready_in"];
    m.drive_reset("rst_n", 0);
    m.drive_reset("rst_n", HIGH);
    for clock in ["clk_src", "clk_dst"] {
        for _ in 0..6 {
            m.rise(clock);
            m.settle();
            assert_eq!(m.wires[ready], 0);
        }
    }
    for _ in 0..2 {
        m.edge("clk_dst", true);
        m.rise("clk_dst");
    }
    for expected in [0, HIGH] {
        m.rise("clk_src");
        m.settle();
        assert_eq!(m.wires[ready], expected);
    }
    library.sites.retain(|s| s.kind != "adff_low_1_falling");
    assert!(synthesize(&source, &library)
        .unwrap_err()
        .contains("adff_low_1_falling"));
}

#[test]
fn yadan_full_blink_transitions_and_stopped_high_reset() {
    const HALF: usize = 6_000_000;
    let mut m = Model::new(&design(BLINK));
    assert_eq!(m.flops.len(), 26);
    m.check_pair("clk", "key_n");
    let count: Vec<_> = (0..23).map(|i| m.names[&format!("count[{i}]")]).collect();
    let led = m.names["led"];
    let restart = |m: &mut Model| {
        m.drive_reset("key_n", 0);
        assert_eq!(m.wires[led], 0);
        assert!(count.iter().all(|&q| m.wires[q] == 0));
        m.drive_reset("key_n", HIGH);
        for _ in 0..2 {
            m.rise("clk");
            assert!(count.iter().all(|&q| m.wires[q] == 0));
            assert_eq!(m.wires[led], 0);
        }
        m.rise("clk");
        assert_eq!(m.wires[count[0]], HIGH);
        assert!(count[1..].iter().all(|&q| m.wires[q] == 0));
    };
    restart(&mut m);
    let low = [
        0xaaaa_aaaa_aaaa_aaaa,
        0xcccc_cccc_cccc_cccc,
        0xf0f0_f0f0_f0f0_f0f0,
        0xff00_ff00_ff00_ff00,
        0xffff_0000_ffff_0000,
        0xffff_ffff_0000_0000,
    ];
    for lit in [HIGH, 0] {
        for base in (0..HALF).step_by(64) {
            m.wires[led] = lit;
            let bits = |i: usize| {
                if i < low.len() {
                    low[i]
                } else {
                    HIGH * ((base >> i) & 1) as u64
                }
            };
            for (i, &q) in count.iter().enumerate() {
                m.wires[q] = bits(i);
            }
            m.rise("clk");
            // Each lane must advance to its successor. Only the last lane
            // of the last group wraps to zero and toggles the lamp.
            let next = (base + 64) % HALF;
            for (i, &q) in count.iter().enumerate() {
                let carry = ((next >> i) & 1) as u64;
                let expected = (bits(i) >> 1) | (carry << 63);
                assert_eq!(m.wires[q], expected, "count[{i}] at {base}..+63");
            }
            assert_eq!(m.wires[led], lit ^ (u64::from(next == 0) << 63));
        }
    }
    assert_eq!(m.wires[led], 1 << 63);
    restart(&mut m);
}

fn serial_line(work: usize) -> bool {
    if work <= 24_000 {
        return true;
    }
    let packet = (work - 1) / 24_000 - 1;
    let symbol = ((work - 1) % 24_000) / 625;
    if symbol >= 20 {
        return true;
    }
    let bytes = [[0u8, 0], [1, 0xe1], [2, 0], [3, 0]];
    match symbol % 10 {
        0 => false,
        9 => true,
        data => bytes[packet][symbol / 10] & (1 << (data - 1)) != 0,
    }
}

#[test]
fn yadan_serial_child_shares_release_but_not_the_rx_synchronizer() {
    let sources = BTreeMap::from([
        ("monitor.xum".into(), MONITOR.into()),
        ("SerialTx.xum".into(), TX.into()),
    ]);
    let build = Project::default()
        .build(&sources, "monitor.xum", &Default::default())
        .unwrap();
    let mut m = Model::new(&build.simulation_design().unwrap());
    m.check_pair("clk", "key_n");
    // 28 monitor bits, 2 RX stages, 42 transmitter bits and 2 release stages.
    assert_eq!(m.flops.len(), 74);
    let rx = m.names["rx"];
    let tx = m.names["tx"];
    let meta = m.names["sampled$meta"];
    assert!(m.flops.iter().any(|f| f.q == meta && f.d == rx));
    assert!(m
        .flops
        .iter()
        .any(|f| f.q == m.names["sampled"] && f.d == meta));
    for end in [96_001, 36_500] {
        m.drive_reset("key_n", 0);
        assert_eq!(m.wires[tx], HIGH);
        m.drive_reset("key_n", HIGH);
        for _ in 0..2 {
            m.rise("clk");
            assert_eq!(m.wires[tx], HIGH);
        }
        for work in 1..=end {
            m.wires[rx] = if work == 47_998 { 0 } else { HIGH };
            m.rise("clk");
            assert_eq!(m.wires[tx] == HIGH, serial_line(work), "TX at {work}");
        }
    }
}

// Read only the delivered bytes. A/B can exchange positions; changing only
// the application-reset selector is still a valid one-driver circuit.
fn replay([links, control]: [u8; 2]) -> [u8; 4] {
    assert_eq!(links & 0xc0, 0xc0);
    assert!(matches!(links & 15, 5 | 10));
    assert!(matches!(links & 0x30, 0x10 | 0x20));
    assert_eq!(control & 0xd0, 0x50);
    let init = (control >> 5) & 1;
    let (mut a, mut b, mut q) = (1, 1, init);
    let mut result = [0; 4];
    for x in &mut result {
        let reset = if links & 0x10 != 0 { a } else { b };
        q = if reset == 1 {
            init
        } else {
            (control >> (1 + 2 * q)) & 1
        };
        (a, b) = (b & (links >> 3), a & (links >> 2));
        *x = q;
    }
    result
}

#[test]
fn independent_image_detects_a_bypassed_release_stage() {
    let root = std::env::temp_dir().join(format!("xumi-async-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    let implement = |device: &str, initial: u8, out: &str| {
        fs::write(root.join("part/device.toml"), device).unwrap();
        fs::write(
            root.join("toggle.xum"),
            TOP.replace("bit = 0", &format!("bit = {initial}")),
        )
        .unwrap();
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&root)
            .args([
                "implement",
                "toggle.xum",
                "--device-data",
                "part",
                "--pins",
                "pins.json",
                "--out",
                out,
            ])
            .output()
            .unwrap()
    };
    let err = implement(
        &DEVICE.replacen("active_high=false", "active_high=true", 1),
        0,
        "retry",
    );
    assert!(!err.status.success());
    let message = String::from_utf8_lossy(&err.stderr);
    assert!(message.contains("adff_low_1"), "{message}");
    assert!(!root.join("retry").exists());

    let run = |initial, out| {
        let response = implement(DEVICE, initial, out);
        assert!(
            response.status.success(),
            "{}",
            String::from_utf8_lossy(&response.stderr)
        );
        let image: [u8; 2] = fs::read(root.join(out).join("image.bit"))
            .unwrap()
            .try_into()
            .unwrap();
        let [links, control] = image;
        assert!(matches!(links, 0xe5 | 0xda));
        assert_eq!(control, 0x56 | (initial << 5));
        let toggled = initial ^ 1;
        assert_eq!(replay(image), [initial, initial, toggled, initial]);
        assert_eq!(
            replay([links ^ 0x30, control]),
            [initial, toggled, initial, toggled]
        );
        image
    };
    let first = run(0, "retry");
    run(1, "changed");
    assert_eq!(run(0, "restored"), first);
    fs::remove_dir_all(root).unwrap();
}
