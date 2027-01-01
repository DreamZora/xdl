//! The receiver knows the fixed wires and address order, not the mapper.
use std::{collections::BTreeMap, fs, process::Command};
use xumi::{
    fabric::{description::compile, synth::synthesize, Cell, Circuit},
    ir::Design,
    project::Project,
};

const DEVICE: &str = include_str!("../experiments/stage190/storage/asymmetric/device.toml");
const SOURCE: &str = include_str!("../experiments/stage190/storage/asymmetric/split.xum");
const PINS: &str = include_str!("../experiments/stage190/storage/asymmetric/pins.json");
const ROWS: &str = include_str!("../experiments/stage190/storage/asymmetric/rows.hex");

fn design(source: &str, data: &str) -> Design {
    Project::default()
        .build_with_images(
            &BTreeMap::from([("top.xum".into(), source.into())]),
            "top.xum",
            &Default::default(),
            &[],
            &BTreeMap::from([("DATA".into(), data.into())]),
        )
        .unwrap()
        .simulation_design()
        .unwrap()
}

fn decode(bytes: &[u8]) -> Option<Vec<u32>> {
    if bytes.len() != 1153 || bytes[1152] != 1 {
        return None;
    }
    let mut rows = vec![0; 512];
    for (i, row) in rows.iter_mut().enumerate() {
        for bit in 0..18 {
            let offset = i * 18 + bit;
            *row |= u32::from((bytes[offset / 8] >> (offset % 8)) & 1) << bit;
        }
        let index = i as u32;
        if *row != (((index ^ 0x12d) << 9) | (index ^ 0x0b6)) {
            return None;
        }
    }
    Some(rows)
}

fn replay(bytes: &[u8]) {
    let mut rows = decode(bytes).unwrap();
    let mut q = 0;
    for (re, rd, we, wr, d, mask, expected) in [
        (true, 0usize, true, 0usize, 0x3ffffu32, 0x20101u32, 0x0b6u32),
        (true, 1, false, 0, 0, 0, 0x12d),
        (false, 0, true, 0, 0, 0x20000, 0x12d),
        (true, 0, true, 0, 0, 0, 0x1b7),
        (true, 1, false, 0, 0, 0, 0x02d),
        (true, 1023, true, 511, 0x3ffff, 0x3ffff, 0x0d2),
        (true, 1022, false, 0, 0, 0, 0x1ff),
    ] {
        if re {
            q = (rows[rd / 2] >> (9 * (rd % 2))) & 511;
        }
        if we {
            rows[wr] = (rows[wr] & !mask) | (d & mask);
        }
        assert_eq!(q, expected, "read address {rd}");
    }
    for bit in [0, 8, 9, 17, 63, 64, 9215, 9216] {
        let mut corrupted = bytes.to_vec();
        corrupted[bit / 8] ^= 1 << (bit % 8);
        assert!(decode(&corrupted).is_none(), "bit {bit}");
    }
}

fn cell<'a>(circuit: &'a Circuit, name: &str) -> &'a Cell {
    circuit.cells.iter().find(|c| c.name == name).unwrap()
}

#[test]
fn one_9k_image_contains_every_ninth_bit_and_recovers_after_refusal() {
    let tmp = std::env::temp_dir().join(format!("xumi-split-{}", std::process::id()));
    fs::create_dir(&tmp).unwrap();
    fs::create_dir(tmp.join("part")).unwrap();
    fs::write(tmp.join("pins.json"), PINS).unwrap();
    fs::write(tmp.join("rows.hex"), ROWS).unwrap();
    let run = |source: &str, data: &str, out: &str, reason: Option<&str>| {
        fs::write(tmp.join("part/device.toml"), data).unwrap();
        fs::write(tmp.join("split.xum"), source).unwrap();
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&tmp)
            .env_clear()
            .args([
                "implement",
                "split.xum",
                "--image",
                "DATA=rows.hex",
                "--device-data",
                "part",
                "--pins",
                "pins.json",
                "--out",
                out,
                "--opt",
                "area-3",
            ])
            .output()
            .unwrap();
        let path = tmp.join(out);
        let diagnostic = String::from_utf8_lossy(&output.stderr);
        assert_eq!(output.status.success(), reason.is_none(), "{diagnostic}");
        if let Some(reason) = reason {
            assert!(diagnostic.contains(reason), "{diagnostic}");
            assert!(!path.exists());
            return;
        }
        replay(&fs::read(path.join("image.bit")).unwrap());
        let circuit: Circuit =
            serde_json::from_slice(&fs::read(path.join("circuit.json")).unwrap()).unwrap();
        assert_eq!(circuit.cells.len(), 68);
        let block = cell(&circuit, "rows");
        assert_eq!(block.kind, "ram_old_512x18:we-high:mask-high:read-9");
        assert_eq!(block.inputs.len(), 59);
        assert_eq!(block.outputs.len(), 9);
        for (pin, port) in [("RCLK", "clk"), ("WCLK", "clk"), ("RE", "re"), ("WE", "we")] {
            assert_eq!(block.inputs[pin], cell(&circuit, port).outputs["O"]);
        }
        for (pin, port, width) in [
            ("R", "rd", 10),
            ("W", "wr", 9),
            ("D", "d", 18),
            ("M", "mask", 18),
        ] {
            for i in 0..width {
                assert_eq!(
                    block.inputs[&format!("{pin}{i}")],
                    cell(&circuit, &format!("{port}[{i}]")).outputs["O"]
                );
            }
        }
        for i in 0..9 {
            assert_eq!(
                block.outputs[&format!("Q{i}")],
                cell(&circuit, &format!("q[{i}]")).inputs["I"]
            );
        }
    };
    run(SOURCE, DEVICE, "first", None);
    run(
        SOURCE,
        &DEVICE.replace("read_width = 9", "read_width = 8"),
        "retry",
        Some("read_width"),
    );
    run(
        &SOURCE.replace("next lane = re", "next lane = we"),
        DEVICE,
        "retry",
        Some("no matching memory geometry"),
    );
    run(SOURCE, DEVICE, "retry", None);
    fs::remove_dir_all(tmp).unwrap();
}

#[test]
fn both_the_mode_and_the_full_consumer_graph_must_match() {
    for (from, to, error) in [
        ("read_width = 9", "read_width = 0", "read_width"),
        ("read_width = 9", "read_width = 6", "read_width"),
        ("read_old", "read_new", "split read_old"),
        ("read_width = 9", "", "expected 9 pins"),
        (",\"R9\"]", "]", "expected 10 pins"),
        (",\"Q8\"]", "]", "expected 9 pins"),
    ] {
        let bad = DEVICE.replacen(from, to, 1);
        let message = compile(&bad).unwrap_err();
        assert!(message.contains(error), "{from}: {message}");
    }
    let dev = compile(DEVICE).unwrap().device;
    for source in [
        SOURCE.replace("read_old", "read_new"),
        SOURCE.replace("re ? bit_at(rd, 0) : lane", "bit_at(rd, 0)"),
        SOURCE.replace(" : lane", " : 0"),
        SOURCE.replace("q = lane ?", "q = bit_at(rd, 0) ?"),
        SOURCE.replace("q = lane ?", "q = !lane ?"),
        SOURCE.replace("17, 9", "16, 8"),
        SOURCE
            .replace("17, 9", "16, 9")
            .replace("8, 0", "7, 0")
            .replace("q: uint[9]", "q: uint[8]"),
        SOURCE.replace("wr, d, we", "wr, sample, we"),
        SOURCE.replace("wr, d, we", "wr, d, bit_at(sample, 0)"),
    ] {
        let message = synthesize(&design(&source, ROWS), &dev).unwrap_err();
        assert!(message.contains("no matching memory geometry"), "{message}");
    }
    let renamed = SOURCE
        .replace("split", "reader")
        .replace("sample", "fetched")
        .replace("lane", "part_number")
        .replace("rows", "store");
    assert_eq!(
        synthesize(&design(&renamed, ROWS), &dev)
            .unwrap()
            .cells
            .len(),
        68
    );
}

// A separate mode library for mapping checks. It is not a routed package.
const LIBRARY: &str = r#"
schema = 2
part = "quarters"
package = "test"
revision = "q"
requires = ["memory"]
bits = 64
wires = ["c","w","r","a","b","e","f","g","h","i","j","k","l","m","n","o","p","q","s","t","u","v","x","y"]
resources = ["io","slot","ff","table"]
sites = [
  {name="clk",mode="ref",resources=["io"],x=0,y=0,pad="clk",pins={out="c"}},
  {name="i",mode="in",resources=["io"],x=0,y=1,pad="i",pins={out="w"}},
  {name="o",mode="out",resources=["io"],x=0,y=2,pad="o",pins={data="x"}},
  {name="ff",mode="ff",resources=["ff"],x=0,y=3,pins={c="c",d="e",q="f"}},
  {name="logic",mode="logic",resources=["table"],x=0,y=4,base=48,pins={a="g",b="h",z="i"}},
  {name="slot",mode="array",resources=["slot"],x=1,y=0,base=0,pins={c="c",k="c",w="w",r="r",a="a",b="b",e="e",f="f",g="g",h="h",i="i",j="j",l="l",m="m",n="n",o="o",p="p",q="q",s="s",t="t",u="u",v="v",x="x",y="y",z="k"}},
]
[recipe]
order = "lsb"
crc = "ccitt_false"
frames = [{source=[0,8]}]

[modes.ref]
role = "clock"
output = "out"
[modes.in]
role = "input"
output = "out"
[modes.out]
role = "output"
input = "data"
[modes.ff]
role = "register"
clock = "c"
input = "d"
output = "q"
edge = "rising"
[modes.logic]
role = "logic"
inputs = ["a","b"]
output = "z"
nodes = [{name="value", op="table", address=["a","b"], start=0}]
result = "value"
[modes.array]
role = "memory"
depth = 4
width = 12
read_width = 3
behavior = "read_old"
ports = {type="split", read_clock="c", write_clock="k", read_enable="r", read_address=["a","b","e","f"], write_address=["g","h"]}
write_enable = "w"
write_active_high = true
data = ["i","j","l","m","n","o","p","q","s","t","u","v"]
output = ["x","y","z"]
init = {start=0}
"#;

const QUARTERS: &str = r#"
module quarters(
    in clk: clock, in rst: reset, in re: bit @tile, in we: bit @tile,
    in rd: uint[4] @tile, in wr: uint[2] @tile, in d: uint[12] @tile,
    out q: uint[3] @tile, out tag: uint[2] @tile
) {
    domain tile = rising(clk) reset sync high(rst)
    sync tile {
        reg which: uint[2] = 3
        ram words: uint[12] depth 4 init DATA
        port result = read_old(words, slice(rd, 3, 2), re)
        let data = result
        let first = bit_at(which, 0) ? slice(data, 5, 3) : slice(data, 2, 0)
        let last = bit_at(which, 0) ? slice(data, 11, 9) : slice(data, 8, 6)
        write words(wr, d, we)
        next which = re ? slice(rd, 1, 0) : which
        drive q = bit_at(which, 1) ? last : first
        drive tag = which
    }
}
"#;

#[test]
fn four_lanes_keep_the_tapped_selector_and_reset_the_result_not_the_array() {
    let dev = compile(LIBRARY).unwrap().device;
    let rows = "688\nfac\n123\n456\n";
    for bad in [
        QUARTERS.replace("bit_at(which, 1)", "bit_at(which, 0)"),
        QUARTERS.replace("bit_at(which, 0)", "bit_at(which, 1)"),
        QUARTERS.replace("tag = which", "tag = slice(first, 1, 0)"),
        QUARTERS.replace("words(wr, d, we)", "words(wr, d, we, d)"),
    ] {
        let msg = synthesize(&design(&bad, rows), &dev).unwrap_err();
        assert!(msg.contains("no matching memory geometry"), "{msg}");
    }
    let c = synthesize(&design(QUARTERS, rows), &dev).unwrap();
    let bank = cell(&c, "words");
    assert_eq!(bank.kind, "ram_old_4x12:we-high:mask-none:read-3");
    for i in 0..4 {
        assert_eq!(
            bank.inputs[&format!("R{i}")],
            cell(&c, &format!("rd[{i}]")).outputs["O"]
        );
    }
    let regs: Vec<_> = c.cells.iter().filter(|c| c.kind == "dff").collect();
    assert_eq!(regs.len(), 3); // two observed selector bits and the valid flag
    let mut nets = vec![0u32; c.cells.iter().map(|c| c.outputs.len()).sum()];
    let gates = |nets: &mut [u32]| {
        for lut in c.cells.iter().filter(|c| c.kind == "lut") {
            let row = lut.inputs.iter().fold(0usize, |x, (pin, &net)| {
                let index: usize = pin[1..].parse().unwrap();
                x | ((nets[net] as usize) << index)
            });
            nets[lut.outputs["O"]] = lut.params[row].into();
        }
    };
    let (words, remainder) = bank.params.as_chunks::<12>();
    assert!(remainder.is_empty());
    assert_eq!(words.len(), 4);
    let mut storage: Vec<u32> = words
        .iter()
        .map(|bits| bits.iter().rev().fold(0, |x, &b| (x << 1) | u32::from(b)))
        .collect();
    // Reset suppresses a write. A later reset must not undo a committed word.
    for (rst, re, we, rd, expected, tag) in [
        (1u32, 1u32, 1u32, 0u32, 0u32, 3u32),
        (0, 1, 0, 4, 4, 0),
        (0, 1, 0, 5, 5, 1),
        (0, 1, 1, 6, 6, 2),
        (0, 0, 0, 7, 6, 2),
        (0, 1, 0, 7, 0, 3),
        (0, 1, 0, 4, 1, 0),
        (1, 1, 1, 5, 0, 3),
        (0, 1, 0, 4, 1, 0),
    ] {
        for (name, value) in [("rst", rst), ("re", re), ("we", we)] {
            nets[cell(&c, name).outputs["O"]] = value;
        }
        for (name, width, value) in [("rd", 4, rd), ("wr", 2, 1), ("d", 12, 1)] {
            for i in 0..width {
                nets[cell(&c, &format!("{name}[{i}]")).outputs["O"]] = (value >> i) & 1;
            }
        }
        gates(&mut nets);
        let read = |name: &str, width| {
            (0..width).rev().fold(0u32, |v, i| {
                (v << 1) | nets[bank.inputs[&format!("{name}{i}")]]
            })
        };
        let next: Vec<_> = regs.iter().map(|reg| nets[reg.inputs["D"]]).collect();
        let mut output = None;
        if nets[bank.inputs["RE"]] != 0 {
            let r = read("R", 4);
            output = Some(storage[(r >> 2) as usize] >> (3 * (r & 3)));
        }
        assert_eq!(nets[bank.inputs["WE"]], we & (1 - rst));
        if nets[bank.inputs["WE"]] != 0 {
            storage[read("W", 2) as usize] = read("D", 12);
        }
        for (reg, value) in regs.iter().zip(next) {
            nets[reg.outputs["Q"]] = value;
        }
        if let Some(out) = output {
            for i in 0..3 {
                nets[bank.outputs[&format!("Q{i}")]] = (out >> i) & 1;
            }
        }
        gates(&mut nets);
        for (name, width, value) in [("q", 3, expected), ("tag", 2, tag)] {
            for i in 0..width {
                assert_eq!(
                    nets[cell(&c, &format!("{name}[{i}]")).inputs["I"]],
                    (value >> i) & 1,
                    "{name}[{i}], rd={rd}"
                );
            }
        }
    }
}
