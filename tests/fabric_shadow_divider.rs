//! Compare every physical consumer to the explicit two-state control.
//! Pruning the count observation must not displace the enable boundary.
use std::collections::BTreeMap;
use xumi::fabric::{
    description::{compile, Description},
    pir::{Delivery, Synthesis},
    Cell, PinMap,
};

const PART: &str = include_str!("../experiments/stage187/logic/scarce/feedback/device.toml");
const ORIGINAL: &str = include_str!("../experiments/stage197/tdcarry/divider.xum");
const DIVIDER: &str = include_str!("../experiments/stage190/reset/output_shadow/divider.xum");

fn deliver(desc: &Description, src: &str, key: u32) -> Result<Delivery, String> {
    let design = xumi::compile("divider.xum", src, &[("KEY".into(), key.into())].into()).unwrap();
    let pins: PinMap = ["clk", "key_n", "led"]
        .map(|name| (name.into(), name.into()))
        .into();
    Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(desc, &pins, 1, None)
}

// Site, not the generated combinational name, defines a physical endpoint.
fn circuit<'a>(desc: &'a Description, result: &'a Delivery) -> BTreeMap<&'a str, &'a Cell> {
    let cells = &result.circuit.cells;
    assert_eq!(cells.len(), 3 + 27 + 6 + 19 + 1);
    assert_eq!(result.layout.sites.len(), cells.len());
    assert!(result.layout.routes.values().all(Vec::is_empty));
    let sites: BTreeMap<_, _> = result
        .layout
        .sites
        .iter()
        .zip(cells)
        .map(|(&i, c)| (desc.device.sites[i].name.as_str(), c))
        .collect();
    assert_eq!(sites.len(), cells.len());
    for (prefix, n) in [("adff_", 27), ("adder:", 6), ("truth:", 19), ("lut", 1)] {
        assert_eq!(
            cells.iter().filter(|c| c.kind.starts_with(prefix)).count(),
            n
        );
    }
    let local = sites["lit"];
    let pad = sites["pad"];
    let invert = sites["invert"];
    assert_eq!(local.name, "lit");
    assert_eq!(local.kind, "adff_high_0");
    assert_eq!(pad.kind, "adff_high_0_ce_high");
    let toggle = sites["toggle"];
    let tick = sites["terminal"].outputs["O"];
    let lit = local.outputs["Q"];
    assert_eq!(toggle.kind, "truth:0110");
    assert_eq!([toggle.inputs["I0"], toggle.inputs["I1"]], [lit, tick]);
    assert_eq!(local.inputs["D"], toggle.outputs["O"]);
    assert_eq!(invert.kind, "truth:10");
    assert_eq!(invert.inputs["I0"], lit);
    assert_eq!(pad.inputs["D"], invert.outputs["O"]);
    assert_eq!(pad.inputs["EN"], tick);
    for ff in [local, pad] {
        assert_eq!(ff.inputs["CLK"], sites["clk"].outputs["O"]);
        assert_eq!(ff.inputs["ARST"], sites["release"].outputs["Q"]);
    }
    assert_eq!(sites["led"].inputs["I"], pad.outputs["Q"]);
    sites
}

type Endpoint<'a> = (&'a str, &'a str);

fn edges<'a>(sites: &BTreeMap<&'a str, &'a Cell>) -> BTreeMap<Endpoint<'a>, Endpoint<'a>> {
    let mut drivers = BTreeMap::new();
    for (&name, &cell) in sites {
        for (pin, &net) in &cell.outputs {
            assert!(drivers.insert(net, (name, pin.as_str())).is_none());
        }
    }
    let mut result = BTreeMap::new();
    for (&name, &cell) in sites {
        for (pin, net) in &cell.inputs {
            result.insert((name, pin.as_str()), drivers[net]);
        }
    }
    result
}

#[test]
fn three_ports_one_user_lamp_same_physical_feedback_and_enable() {
    let part = compile(PART).unwrap();
    let reference = ORIGINAL
        .replace("out q: uint[23] @sys, ", "")
        .replace("drive q = count", "");
    for key in [3, 0, 2, 1, 3] {
        let control = deliver(&part, &reference, key).unwrap();
        let single = deliver(&part, DIVIDER, key).unwrap();
        assert!(single.mapping.contains("-output-shadow"));
        assert!(!control.mapping.contains("-output-shadow"));
        assert_eq!(single.image, (1u16 << key).to_le_bytes());
        assert_eq!(single.image, control.image);
        let actual = circuit(&part, &single);
        let expected = circuit(&part, &control);
        assert_eq!(actual["pad"].name, "lit$output_shadow");
        assert_eq!(actual["invert"].name, "lit$output_inv");
        assert_eq!(expected["pad"].name, "pad");
        assert_eq!(edges(&actual), edges(&expected));
        for (name, cell) in actual {
            assert_eq!(cell.kind, expected[name].kind, "{name}");
            assert_eq!(cell.params, expected[name].params, "{name}");
        }
    }
    for name in ["invert", "pad"] {
        let missing = PART
            .lines()
            .filter(|line| !line.contains(&format!("name=\"{name}\"")))
            .collect::<Vec<_>>()
            .join("\n");
        assert!(deliver(&compile(&missing).unwrap(), DIVIDER, 3).is_err());
    }
    let error = xumi::compile(
        "divider.xum",
        DIVIDER,
        &[("KEY".into(), 4u32.into())].into(),
    )
    .unwrap_err();
    assert_eq!(error.code, "E_CONSTRAINT");
    let restored = deliver(&part, DIVIDER, 3).unwrap();
    assert_eq!(restored.image, [8, 0]);
    circuit(&part, &restored);
}

#[test]
fn unmodified_blink_matches_every_physical_pin_after_a_frequency_edit() {
    const BLINK: &str = include_str!("../experiments/stage194/eg4/yadan_blink.xum");
    let part = compile(PART).unwrap();
    let pins: PinMap = ["clk", "key_n", "led"]
        .map(|name| (name.into(), name.into()))
        .into();
    for (hz, key) in [(24_000_000u32, 3), (23_987_712, 0), (24_000_000, 3)] {
        let design = xumi::compile(
            "yadan_blink.xum",
            BLINK,
            &[("CLK_HZ".into(), hz.into())].into(),
        )
        .unwrap();
        let view = Synthesis {
            design: &design,
            timing: &Default::default(),
        };
        let got = view.run(&part, &pins, 1, None).unwrap();
        let reference = deliver(&part, DIVIDER, key).unwrap();
        assert_eq!(got.image, (1u16 << key).to_le_bytes());
        let expected = circuit(&part, &reference);
        let actual = circuit(&part, &got);
        assert_eq!(edges(&actual), edges(&expected));
        for (site, cell) in actual {
            assert_eq!(cell.kind, expected[site].kind, "{site}");
            assert_eq!(cell.params, expected[site].params, "{site}");
        }
        if key == 0 {
            let cut = PART
                .lines()
                .filter(|line| !line.contains("name=\"invert\""))
                .collect::<Vec<_>>()
                .join("\n");
            assert!(view.run(&compile(&cut).unwrap(), &pins, 1, None).is_err());
        }
    }
}
