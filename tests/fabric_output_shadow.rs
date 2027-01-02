//! A pad-only register cannot feed its own XOR. Verify the observation
//! boundary, not just whether a circuit with two flops fits.
use std::collections::BTreeMap;
use xumi::fabric::{
    description::compile,
    pir::{incremental::Proposal, Delivery, Fabric, Synthesis},
    PinMap,
};
use xumi::sim::{EventInterpreter, Values};

const PART: &str = include_str!("../experiments/stage190/reset/output_shadow/device.toml");
const TOGGLE: &str = include_str!("../experiments/stage190/reset/toggle.xum");

fn pins() -> PinMap {
    [("clk", "C"), ("rst_n", "R"), ("en", "E"), ("q", "O")]
        .map(|(p, pad)| (p.into(), pad.into()))
        .into()
}

fn implement(part: &str, text: &str, pins: &PinMap) -> Result<Delivery, String> {
    let device = compile(part).unwrap();
    let design = xumi::compile("toggle.xum", text, &Default::default()).unwrap();
    Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(&device, pins, 1, None)
}

#[test]
fn common_release_preserves_the_edge_and_never_initializes_power_up() {
    for (edge, init) in [("rising", false), ("falling", true)] {
        let rising = edge == "rising";
        let source = TOGGLE
            .replace("rising", edge)
            .replace("bit = 0", if init { "bit = 1" } else { "bit = 0" });
        let part = PART
            .replace("rising", edge)
            .replace("value=false", &format!("value={init}"));
        let result = implement(&part, &source, &pins()).unwrap();
        assert!(result.mapping.ends_with("-output-shadow"));
        assert_eq!(result.image, [6]);
        let device = compile(&part).unwrap().device;
        let cells = &result.circuit.cells;
        assert_eq!(cells.len(), 11);
        let places: BTreeMap<_, _> = result
            .layout
            .sites
            .iter()
            .enumerate()
            .map(|(id, &site)| (device.sites[site].name.as_str(), id))
            .collect();
        assert_eq!(places.len(), 11);
        let at = |name: &str| &cells[places[name]];
        let local = at("state");
        let pad = at("copy");
        let inv = at("inv");
        assert_eq!(local.name, "stored");
        assert_eq!(pad.name, "stored$output_shadow");
        assert_eq!(inv.name, "stored$output_inv");
        let suffix = if rising { "" } else { "_falling" };
        let value = u8::from(init);
        assert_eq!(local.kind, format!("adff_high_{value}{suffix}"));
        assert_eq!(pad.kind, format!("adff_high_{value}_ce_high{suffix}"));
        let clk = at("clk").outputs["O"];
        let en = at("en").outputs["O"];
        let state = local.outputs["Q"];
        for (name, input) in [
            ("first", at("zero").outputs["O"]),
            ("release", at("first").outputs["Q"]),
        ] {
            let stage = at(name);
            assert_eq!(stage.kind, format!("adff_low_1{suffix}"));
            assert_eq!(stage.inputs["D"], input);
            assert_eq!(stage.inputs["CLK"], clk);
            assert_eq!(stage.inputs["ARST"], at("rst").outputs["O"]);
        }
        assert_eq!(at("zero").kind, "truth:0");
        let xor = at("xor");
        assert_eq!([xor.inputs["I0"], xor.inputs["I1"]], [en, state]);
        assert_eq!(inv.inputs["I0"], state);
        assert_eq!(local.inputs["D"], xor.outputs["O"]);
        assert_eq!(pad.inputs["EN"], en);
        assert_eq!(pad.inputs["D"], inv.outputs["O"]);
        assert_eq!(at("pad").inputs["I"], pad.outputs["Q"]);
        for ff in [local, pad] {
            assert_eq!(ff.inputs["CLK"], clk);
            assert_eq!(ff.inputs["ARST"], at("release").outputs["Q"]);
        }
        let paths = result.analysis["paths"].as_array().unwrap();
        for (pin, start) in [
            ("D", "state"),
            ("EN", "en"),
            ("ARST", "release"),
            ("CLK", "clk"),
        ] {
            let path = paths
                .iter()
                .find(|p| p["to"] == places["copy"] && p["to_pin"] == pin)
                .unwrap();
            assert_eq!(path["from"], places[start]);
            assert_eq!(path["capture_rising"], rising);
            assert!(path["delay_ps"].is_null()); // No fabricated cell delays.
        }
        assert!(paths
            .iter()
            .any(|p| p["from"] == places["copy"] && p["to"] == places["pad"]));

        // Evaluate the selected truth rows for all correlated and
        // uncorrelated initial values. CE cannot heal a mismatch while off.
        let truth = |cell: &xumi::fabric::Cell, row: usize| {
            cell.kind.strip_prefix("truth:").unwrap().as_bytes()[row] == b'1'
        };
        for q in [false, true] {
            for output in [false, true] {
                for enable in [false, true] {
                    let next = truth(xor, 2 * usize::from(q) + usize::from(enable));
                    let observed = if enable {
                        truth(inv, usize::from(q))
                    } else {
                        output
                    };
                    assert_eq!(next, q ^ enable);
                    assert_eq!(observed == next, enable || q == output);
                }
            }
        }

        let design = xumi::compile("toggle.xum", &source, &Default::default()).unwrap();
        let event = |active: bool, reset: bool, enabled: bool| -> Values {
            [
                ("clk", active == rising),
                ("rst_n", !reset),
                ("en", enabled),
            ]
            .map(|(name, bit)| (name.into(), u8::from(bit).into()))
            .into()
        };
        let mut sim = EventInterpreter::new(&design).unwrap();
        assert_eq!(sim.event(&event(false, false, true)).unwrap()["q"], None);
        assert_eq!(
            sim.event(&event(true, false, true)).unwrap_err().code,
            "E_UNINITIALIZED"
        );
        let mut sim = EventInterpreter::new(&design).unwrap();
        for (active, reset, enabled, expected) in [
            (false, true, false, init),
            (true, false, true, init),
            (false, false, true, init),
            (true, false, true, init),
            (false, false, true, init),
            (true, false, true, !init),
            (false, false, false, !init),
            (true, false, false, !init),
            (true, true, false, init),
        ] {
            assert_eq!(
                sim.event(&event(active, reset, enabled)).unwrap()["q"],
                Some(u8::from(expected).into())
            );
        }
    }
}

#[test]
fn decline_mismatched_controls_or_another_observation_but_keep_direct_delivery() {
    for (from, to) in [
        ("r=\"release\",e=\"e\"", "r=\"first\",e=\"e\""),
        ("clk=\"c\",r=\"release\",e=", "clk=\"r\",r=\"release\",e="),
        ("e=\"e\",d=\"inv\"", "e=\"r\",d=\"inv\""),
        ("d=\"inv\",q=\"out\"", "d=\"local\",q=\"out\""),
        ("value=false},enable", "value=true},enable"),
        ("pin=\"e\",active_high=true", "pin=\"e\",active_high=false"),
        ("resources=[\"copy\"]", "resources=[\"state\"]"),
        ("truth=\"0110\"", "truth=\"1001\""),
    ] {
        let changed = PART.replace(from, to);
        assert_ne!(changed, PART);
        assert!(implement(&changed, TOGGLE, &pins()).is_err(), "{from}");
    }
    let opposite = PART
        .lines()
        .map(|line| {
            if line.starts_with("enabled=") {
                line.replace("rising", "falling")
            } else {
                line.to_owned()
            }
        })
        .collect::<Vec<_>>()
        .join("\n");
    assert!(implement(&opposite, TOGGLE, &pins()).is_err());
    assert!(implement(PART, &TOGGLE.replace("async_sync", "async"), &pins()).is_err());
    let mut unreset = pins();
    unreset.remove("rst_n");
    let source = TOGGLE
        .replace("in rst_n: reset, ", "")
        .replace("async_sync low(rst_n)", "none")
        .replace("bit = 0", "bit");
    assert!(implement(PART, &source, &unreset).is_err());
    let mut observed = pins();
    observed.insert("extra".into(), "X".into());
    for (wire, exposed) in [("local", "stored"), ("d", "en ^ stored")] {
        let extra = format!(
            r#"{{name="extra",mode="put",x=5,y=2,resources=["extra"],pad="X",pins={{p="{wire}"}}}},"#
        );
        let part = PART
            .replace("\"inv\",\"copy\"]", "\"inv\",\"copy\",\"extra\"]")
            .replace("sites=[", &format!("sites=[\n{extra}"));
        let source = TOGGLE
            .replace("out q:", "out extra: bit @sys, out q:")
            .replace(
                "drive q = stored",
                &format!("drive extra = {exposed}\n        drive q = stored"),
            );
        assert!(implement(&part, &source, &observed).is_err());
        // Same circuit is physically routable when both states really are
        // specified. A new output cannot lose its pre-reset correlation.
        let explicit = source
            .replace(
                "next stored =",
                "reg lamp: bit = 0\n        next lamp = en ? !stored : lamp\n        next stored =",
            )
            .replace("drive q = stored", "drive q = lamp");
        let result = implement(&part, &explicit, &observed).unwrap();
        assert!(!result.mapping.contains("output-shadow"));
    }
    // Changing only a declaration, even an unused one, can invalidate
    // isolation. The package pin alone cannot constrain an alternate site.
    for (other, wire) in [("O", "r"), ("unbound", "out")] {
        let alternate = format!(
            r#"{{name="alternate",mode="put",x=5,y=3,resources=["pad"],pad="{other}",pins={{p="{wire}"}}}},"#
        );
        let ambiguous = PART.replace("sites=[", &format!("sites=[\n{alternate}"));
        assert!(implement(&ambiguous, TOGGLE, &pins()).is_err());
    }
    for (from, to) in [("out", "r"), ("r", "out")] {
        let switched = PART.replace(
            "[modes]",
            &format!(
                r#"switches=[{{name="tap",from="{from}",to="{to}",writes=[{{bit=3,value=true}}]}}]
[modes]"#
            ),
        );
        assert!(implement(&switched, TOGGLE, &pins()).is_err());
    }
    let direct = PART.replace("pins={p=\"out\"}", "pins={p=\"local\"}");
    let result = implement(&direct, TOGGLE, &pins()).unwrap();
    assert_eq!(result.image, [0]);
    assert_eq!(result.circuit.cells.len(), 9);
    assert!(!result.mapping.contains("output-shadow"));
}

#[test]
fn restored_checkpoint_rechecks_the_enable_and_original_state_identity() {
    let desc = compile(PART).unwrap();
    let fabric = Fabric::from_description(&desc).for_session();
    let mut result = implement(PART, TOGGLE, &pins()).unwrap();
    let prior = Proposal::capture(&fabric, &mut result).unwrap();
    let mut saved = serde_json::to_value(&prior).unwrap();
    let reconsider = |proposal: &Proposal, source: &str| {
        let design = xumi::compile("toggle.xum", source, &Default::default()).unwrap();
        let view = Synthesis {
            design: &design,
            timing: &Default::default(),
        };
        proposal
            .reconsider(&view, &fabric, &desc.bindings, &pins(), None)
            .unwrap()
    };
    assert!(reconsider(&prior, &TOGGLE.replace("stored", "other")).is_none());
    saved["cells"]["stored$output_shadow"]["inputs"]["EN"] = serde_json::json!(["rst_n", "O"]);
    let stale: Proposal = serde_json::from_value(saved).unwrap();
    assert!(reconsider(&stale, TOGGLE).is_none());
    let restored: Proposal = serde_json::from_value(serde_json::to_value(prior).unwrap()).unwrap();
    let (checked, work) = reconsider(&restored, TOGGLE).unwrap();
    assert_eq!(work["reused_sites"], 11);
    assert_eq!(checked.circuit, result.circuit);
    assert_eq!(checked.analysis, result.analysis);
    assert_eq!(checked.image, result.image);
}
