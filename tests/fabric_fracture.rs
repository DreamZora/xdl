//! The two outputs below are recovered from a nine-byte bank and the
//! externally specified pad order, without consulting production placement.
use serde_json::Value;
use std::{fs, path::PathBuf, process::Command};

const PART: &str = include_str!("../experiments/stage187/fracture/part/device.toml");
const PINS: &str = include_str!("../experiments/stage187/fracture/pins.json");
const SHARED: &str = include_str!("../experiments/stage187/fracture/shared.xum");
const SPLIT: &str = include_str!("../experiments/stage187/fracture/split.xum");

struct Board(PathBuf);

impl Board {
    fn new(case: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xumi-paired-{case}-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::create_dir(root.join("part")).unwrap();
        fs::write(root.join("pins.json"), PINS).unwrap();
        fs::write(root.join("part/device.toml"), PART).unwrap();
        Self(root)
    }

    fn run(&self, name: &str, source: &str, args: &[&str]) -> Result<Vec<u8>, String> {
        fs::write(self.0.join("pair.xum"), source).unwrap();
        let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args([
                "implement",
                "pair.xum",
                "--device-data",
                "part",
                "--pins",
                "pins.json",
                "--out",
                name,
            ])
            .args(args)
            .output()
            .unwrap();
        if !result.status.success() {
            assert!(!self.0.join(name).exists());
            return Err(String::from_utf8(result.stderr).unwrap());
        }
        let receipt: Value = serde_json::from_slice(&result.stdout).unwrap();
        assert_eq!(receipt["timing_analysis"]["scenarios"]["status"], "met");
        assert_eq!(receipt["resources"]["lut"], 2);
        assert!(receipt["mapping"].as_str().unwrap().contains("-paired-"));
        if args.contains(&"--resume") {
            assert_eq!(receipt["incremental"]["action"], "reuse");
        }
        fs::read(self.0.join(name).join("image.bit")).map_err(|e| e.to_string())
    }
}

impl Drop for Board {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn bit(image: &[u8], n: usize) -> usize {
    usize::from((image[n / 8] >> (7 - n % 8)) & 1)
}

fn read(image: &[u8], pins: usize) -> (usize, usize) {
    assert_eq!(image.len(), 9);
    assert_eq!(image[8] & 0xcf, 0xc0, "both exits on, spare bits clear");
    let sel = if bit(image, 66) == 1 {
        pins >> 8
    } else {
        pins >> 1
    } & 1;
    let pair = (pins & 1) | (sel << 1);
    let tap = pair | (pins & 28);
    let main = if bit(image, 67) == 1 {
        32 | pair | ((pins >> 3) & 28)
    } else {
        tap | (pins & 32)
    };
    (bit(image, tap), bit(image, main))
}

fn parity(x: usize) -> usize {
    x.count_ones() as usize & 1
}

fn check_shared(image: &[u8], asymmetric: bool, swapped: bool) {
    assert_eq!(image[8], 0xc0);
    for x in 0..64 {
        let pins = if swapped {
            (x & !10) | ((x & 2) << 2) | ((x & 8) >> 2)
        } else {
            x
        };
        let p = if asymmetric {
            usize::from(x & 3 == 3) ^ parity(x & 28)
        } else {
            parity(x & 31)
        };
        assert_eq!(read(image, pins), (p, p ^ (x >> 5)), "x={x}");
    }
}

fn check_split(image: &[u8], select_i: bool) {
    assert_eq!(image[8], if select_i { 0xf0 } else { 0xd0 });
    let common = if select_i { 257 } else { 3 };
    for x in 0..512 {
        let p = parity(x & (common | 28));
        let right = common | 224;
        let q = usize::from(x & right == right);
        assert_eq!(read(image, x), (p, q), "x={x}");
    }
}

#[test]
fn both_views_of_the_bank_decode_for_every_profile() {
    let board = Board::new("profiles");
    for goal in ["area", "balanced", "timing"] {
        for level in 1..=3 {
            let opt = format!("{goal}-{level}");
            let args = ["--opt", opt.as_str()];
            let shared = board.run(&format!("shared-{opt}"), SHARED, &args).unwrap();
            check_shared(&shared, false, false);
            let split = board.run(&format!("split-{opt}"), SPLIT, &args).unwrap();
            check_split(&split, false);
        }
    }
}

#[test]
fn shared_field_conflicts_and_board_pin_changes() {
    let board = Board::new("shared");
    let initial = board.run("initial", SHARED, &["--checkpoint"]).unwrap();
    check_shared(&initial, false, false);
    let again = board
        .run("resume", SHARED, &["--resume", "initial/checkpoint.json"])
        .unwrap();
    assert_eq!(again, initial);

    let inverted = SHARED.replace(
        "drive p = a ^ b ^ c ^ d ^ e",
        "drive p = !(a ^ b ^ c ^ d ^ e)",
    );
    let one_row = SHARED.replace(
        "drive p = a ^ b ^ c ^ d ^ e",
        "drive p = a ^ b ^ c ^ d ^ e ^ !(a | b | c | d | e)",
    );
    let reverse = one_row
        .replace("out p: bit, out q: bit", "out q: bit, out p: bit")
        .replace("    drive q = a ^ b ^ c ^ d ^ e ^ f\n", "")
        .replace(
            "    drive p =",
            "    drive q = a ^ b ^ c ^ d ^ e ^ f\n    drive p =",
        );
    for (name, source) in [
        ("invert", &inverted),
        ("row", &one_row),
        ("reverse", &reverse),
    ] {
        let err = board.run(name, source, &[]).unwrap_err();
        assert!(err.contains("configuration bit 0"), "{err}");
    }
    let asymmetric = SHARED.replace("a ^ b", "(a & b)");
    let changed = board.run("changed", &asymmetric, &[]).unwrap();
    check_shared(&changed, true, false);
    let pins = PINS
        .replace("\"b\": \"3\"", "\"b\": \"5\"")
        .replace("\"d\": \"5\"", "\"d\": \"3\"");
    fs::write(board.0.join("pins.json"), pins).unwrap();
    let swapped = board.run("swap", &asymmetric, &[]).unwrap();
    assert_ne!(swapped, changed);
    check_shared(&swapped, true, true);
    let mut broken = swapped.clone();
    broken[0] ^= 0x80;
    assert_eq!(read(&broken, 0), (1, 1));
    fs::write(board.0.join("pins.json"), PINS).unwrap();
    assert_eq!(board.run("restored", SHARED, &[]).unwrap(), initial);
}

#[test]
fn an_invalid_mode_points_back_to_the_physical_rows_of_every_view() {
    let board = Board::new("alias");
    let data = board.0.join("part/device.toml");
    let mut offsets: Vec<_> = (0..32).collect();
    let table = |rows: &[usize]| {
        let (before, upper) = PART.split_once("[modes.upper]").unwrap();
        let upper = upper.replacen("start = 0", &format!("offsets = {rows:?}"), 1);
        format!("{before}[modes.upper]{upper}")
    };
    offsets[16] = 1;
    fs::write(&data, table(&offsets)).unwrap();
    // SHARED does not select upper. Even an unused declaration must be checked.
    let err = board.run("retry", SHARED, &[]).unwrap_err();
    for text in [
        "E_DEVICE_DATA: device.toml: line ",
        "logical row 8: aliased parameter offset 1",
        "configuration bit 33:",
        "site \"upper\" (line ",
        "table \"value\" (mode line ",
        "physical row 1;",
        "physical row 16;",
        "site \"wide\" (line ",
        "physical row 33;",
    ] {
        assert!(err.contains(text), "expected {text:?} in {err}");
    }
    assert!(!err.contains("site \"tap\""), "{err}");
    offsets[16] = 16;
    fs::write(&data, table(&offsets)).unwrap();
    check_split(&board.run("retry", SPLIT, &[]).unwrap(), false);
}

#[test]
fn a_shared_input_must_carry_one_net_and_both_outputs_need_exits() {
    let board = Board::new("exits");
    let initial = board.run("initial", SPLIT, &[]).unwrap();
    check_split(&initial, false);
    let short = SPLIT.replace("a & b", "a & i");
    let err = board.run("short", &short, &[]).unwrap_err();
    assert!(
        err.contains("need 9 distinct signals") && err.contains("8 input wires"),
        "{err}"
    );
    let moved = short.replace("a ^ b", "a ^ i");
    check_split(&board.run("moved", &moved, &[]).unwrap(), true);

    let data = board.0.join("part/device.toml");
    let (head, tail) = PART.split_once("[[switches]]\nname = \"exit_q\"").unwrap();
    let (_, scenarios) = tail.split_once("[scenarios]").unwrap();
    let sealed = format!(
        "{head}[scenarios]{}",
        scenarios.replace(", exit_q = [5, 9]", "")
    );
    fs::write(&data, sealed).unwrap();
    let err = board.run("sealed", SHARED, &[]).unwrap_err();
    assert!(err.contains("no path"), "{err}");
    fs::write(
        &data,
        PART.replace("resources = [\"port_q\"]", "resources = [\"port_p\"]"),
    )
    .unwrap();
    let err = board.run("collision", SPLIT, &[]).unwrap_err();
    assert!(err.contains("occupied by"), "{err}");
    fs::write(data, PART).unwrap();
    assert_eq!(board.run("restored", SPLIT, &[]).unwrap(), initial);
}
