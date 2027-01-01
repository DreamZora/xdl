//! A spare address bit is useful only when its physical arc and route exist.
use serde_json::Value;
use std::{fs, path::Path, process::Command};

const DEVICE: &str = include_str!("../experiments/stage195/pins/device.toml");
const PINS: &str = include_str!("../experiments/stage195/pins/pins.json");
const MASK: &str = include_str!("../experiments/stage195/pins/mask.xum");

fn run(root: &Path, case: &str, source: &str, select: bool) -> ([u8; 2], Value) {
    fs::write(root.join("device.toml"), source).unwrap();
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.env_clear().current_dir(root).args([
        "implement",
        "mask.xum",
        "--device-data",
        ".",
        "--pins",
        "pins.json",
        "--out",
        case,
    ]);
    if select {
        cmd.args(["--opt", "timing-3"]);
    }
    let result = cmd.output().unwrap();
    assert!(
        result.status.success(),
        "{case}: {}",
        String::from_utf8_lossy(&result.stderr)
    );
    let report: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(report["timing_analysis"]["scenarios"]["status"], "met");
    let bytes = fs::read(root.join(case).join("image.bit")).unwrap();
    (bytes.try_into().unwrap(), report)
}

// Address pins are (south, east, west), independent of the input order.
// Test both values of each undriven pin, not just one tied-off model.
fn valid([table, switches]: [u8; 2]) -> bool {
    if !matches!(switches, 0x51 | 0x54 | 0x61) {
        return false;
    }
    for row in 0..8u8 {
        let a = if switches & 1 != 0 { row & 1 } else { row >> 2 };
        let b = if switches & 16 != 0 {
            row >> 1
        } else {
            row >> 2
        };
        if table >> row & 1 != a & !b & 1 {
            return false;
        }
    }
    true
}

#[test]
fn spare_fast_input_is_used_only_when_characterized_and_reachable() {
    let dir = std::env::temp_dir().join(format!("xumi-pins-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::write(dir.join("pins.json"), PINS).unwrap();
    fs::write(dir.join("mask.xum"), MASK).unwrap();
    let (old, _) = run(&dir, "ordinary", DEVICE, false);
    assert_eq!(old, [0x22, 0x51]);
    let (fast, report) = run(&dir, "complete", DEVICE, true);
    assert_eq!(fast, [0x0a, 0x61]);
    assert_eq!(report["mapping"], "compact-arrival");
    assert_eq!(
        report["optimization"]["candidates"]
            .as_array()
            .unwrap()
            .len(),
        3
    );
    // Five arcs: 20 + 20 + 80 + 20 + 20 ps, not the old 480 ps.
    let checks = &report["timing_analysis"]["scenarios"]["corners"]["nominal"]["checks"];
    let mut setup: Vec<_> = checks
        .as_array()
        .unwrap()
        .iter()
        .filter(|r| r["check"] == "setup")
        .map(|r| r["slack_ps"].as_str().unwrap())
        .collect();
    setup.sort_unstable();
    assert_eq!(setup, ["840", "870"]);
    assert!(valid(fast) && valid(old));
    assert!(!valid([old[0], fast[1]]));
    assert!(!valid([fast[0], old[1]]));
    for bit in 0..8 {
        assert!(!valid([fast[0] ^ (1 << bit), fast[1]]));
    }

    let extra = DEVICE.split_once("[scenarios.corners.nominal]").unwrap().1;
    let two = format!(
        "{DEVICE}\n[scenarios.corners.other]{}",
        extra
            .replace(".nominal.", ".other.")
            .replace("[5,80]", "[5,450]")
    );
    let (name, body) = DEVICE.split_once("[[switches]]\nname = \"b2\"").unwrap();
    let tail = &body[body.find("[[switches]]").unwrap()..];
    let blocked = format!("{name}{}", tail.replace("b2=[10,20],", ""));
    for (case, data) in [
        ("other", two),
        ("gap", DEVICE.replace("gate.comb.west.result = [5,80]", "")),
        ("partial", DEVICE.replace("[5,80]", "{max=80}")),
        ("closed", blocked),
        (
            "equal",
            DEVICE
                .replace("[5,80]", "[5,50]")
                .replace("[5,400]", "[5,50]"),
        ),
    ] {
        let (selected, report) = run(&dir, case, &data, true);
        assert_eq!(selected, old, "{case}");
        assert_eq!(
            report["optimization"]["candidates"]
                .as_array()
                .unwrap()
                .len(),
            2
        );
    }
    assert_eq!(run(&dir, "restored", DEVICE, true).0, fast);
    fs::remove_dir_all(dir).unwrap();
}
