//! Local wires are electrical identities, not names to look up in a parent.
use xumi::fabric::{description::compile, pir::Synthesis, PinMap};

const DEVICE: &str = include_str!("../experiments/stage184/tiles/device.toml");
const SOURCE: &str = include_str!("../experiments/stage184/tiles/twins.xum");

fn run(device: &str, source: &str) -> Result<Vec<u8>, String> {
    let desc = compile(device)?;
    let pins: PinMap = ["a", "b", "c", "d", "q", "r"]
        .into_iter()
        .enumerate()
        .map(|(i, n)| (n.into(), (i + 1).to_string()))
        .collect();
    let design = xumi::compile("twins.xum", source, &Default::default()).unwrap();
    let view = Synthesis {
        design: &design,
        timing: &Default::default(),
    };
    Ok(view.run(&desc, &pins, 1, None)?.image)
}

#[test]
fn repeated_tiles_keep_physical_ownership_and_relative_addressing() {
    let desc = compile(DEVICE).unwrap();
    let [west, east] = &desc.device.sites[6..] else {
        panic!("expected two local sites")
    };
    assert_eq!((west.name.as_str(), west.x, west.y), ("west.cell", 2, 1));
    assert_eq!((east.name.as_str(), east.x, east.y), ("east.cell", 4, 3));
    assert_ne!(west.resources, east.resources);
    assert_ne!(west.pins["I0"], east.pins["I0"]);
    assert_eq!(west.params[2], [5]);
    assert_eq!(east.params[2], [21]);
    assert_eq!(east.writes, [31]);
    assert_eq!(run(DEVICE, SOURCE).unwrap(), [0x6f, 0x1f]);
    let shifted = DEVICE.replace("x=3, y=2", "x=8, y=-2");
    let placed = compile(&shifted).unwrap().device.sites;
    assert_eq!(
        (placed[6].x, placed[6].y, placed[7].x, placed[7].y),
        (2, 1, 9, -1)
    );
    let swapped = DEVICE
        .replace("base=8, ports", "base=0, ports")
        .replace("y=0, base=0, ports", "y=0, base=8, ports");
    assert_eq!(run(&swapped, SOURCE).unwrap(), [0x1f, 0x6f]);
    let shared = DEVICE.replace("base=8, ports", "base=0, ports");
    let error = run(&shared, SOURCE).unwrap_err();
    assert!(error.contains("configuration bit"), "{error}");
    assert_eq!(
        run(&shared, &SOURCE.replace("c & d", "c ^ d")).unwrap(),
        [0x6f, 0]
    );
    assert_eq!(
        run(DEVICE, &SOURCE.replace("c & d", "c | d")).unwrap(),
        [0x6f, 0x7f]
    );
    assert_eq!(run(DEVICE, SOURCE).unwrap(), [0x6f, 0x1f]);
}

#[test]
fn bad_tile_data_is_rejected_without_implicit_binding() {
    for (from, to, expected) in [
        ("kind=\"pair\"", "kind=\"missing\"", "unknown tile type"),
        ("name=\"east\"", "name=\"west\"", "duplicate tile"),
        ("a=\"c\", ", "", "missing tile port"),
        ("a=\"c\"", "a=\"c\", open=\"d\"", "unknown tile port"),
        ("a=\"c\"", "a=\"west.u\"", "unknown external wire"),
        ("to=\"u\"", "to=\"c\"", "unknown tile wire"),
        ("p=\"d\"", "p=\"east.u\"", "unknown outer wire"),
        ("x=\"u\"", "wrong=\"u\"", "missing pin"),
        (
            "resources=[\"logic\"]",
            "resources=[\"a\"]",
            "unknown tile resource",
        ),
        ("x=3, y=2", "x=2147483647, y=2", "tile x overflow"),
        ("base=8, ports", "base=4294967295, ports", "overflows"),
        ("base=8, ports", "base=9, ports", "out of range"),
        (
            "wires = [\"a\"",
            "wires = [\"west.u\",\"a\"",
            "duplicate wire",
        ),
        (
            "name=\"a\", mode",
            "name=\"west.cell\", mode",
            "duplicate site",
        ),
    ] {
        let raw = DEVICE.replacen(from, to, 1);
        assert_ne!(raw, DEVICE);
        let error = compile(&raw).unwrap_err();
        assert!(error.contains(expected), "{error}");
    }
    let instance = DEVICE
        .lines()
        .find(|s| s.contains("name=\"west\""))
        .unwrap();
    // Charge repeated records before testing or allocating the expanded
    // graph; choose a long, valid name to reach the size budget quickly.
    let text = DEVICE.replace(
        "name=\"cell\"",
        &format!("name=\"{}\"", "k".repeat(1 << 20)),
    );
    let rows = (0..66)
        .map(|i| instance.replace("west", &format!("r{i}")))
        .collect::<Vec<_>>()
        .join("\n");
    let huge = text.replace(instance, &rows);
    assert!(compile(&huge)
        .unwrap_err()
        .contains("tile expansion budget"));
    assert_eq!(run(DEVICE, SOURCE).unwrap(), [0x6f, 0x1f]);
}
