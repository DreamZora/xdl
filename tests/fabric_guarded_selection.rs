//! A whole-word clear must fit the same fixed feedback paths as the
//! equivalent masked circuit. Compare named endpoints, not local net IDs.
use serde_json::Value;
use std::collections::BTreeMap;
use xumi::fabric::{
    description::{compile, Description},
    pir::{Delivery, Synthesis},
    Cell, PinMap,
};

const PART: &str = include_str!("../experiments/stage187/logic/scarce/feedback/device.toml");
const PINS: &str = include_str!("../experiments/stage187/logic/scarce/feedback/pins.json");
const SOURCE: &str = include_str!("../experiments/stage197/tdcarry/divider.xum");

fn deliver(part: &Description, source: &str, key: u32) -> Result<Delivery, String> {
    let board: Value = serde_json::from_str(PINS).unwrap();
    let pins: PinMap = serde_json::from_value(board["pins"].clone()).unwrap();
    let design =
        xumi::compile("divider.xum", source, &[("KEY".into(), key.into())].into()).unwrap();
    Synthesis {
        design: &design,
        timing: &Default::default(),
    }
    .run(part, &pins, 1, None)
}

fn connections(part: &Description, delivery: &Delivery) -> BTreeMap<String, String> {
    let sites: BTreeMap<&str, &Cell> = delivery
        .layout
        .sites
        .iter()
        .zip(&delivery.circuit.cells)
        .map(|(&site, cell)| (part.device.sites[site].name.as_str(), cell))
        .collect();
    assert_eq!(sites.len(), 79);
    assert!(delivery.layout.routes.values().all(Vec::is_empty));

    let mut sources = BTreeMap::new();
    for (site, cell) in &sites {
        for (pin, net) in &cell.outputs {
            assert!(sources.insert(*net, format!("{site}.{pin}")).is_none());
        }
    }
    let mut paths = BTreeMap::new();
    for (site, cell) in &sites {
        paths.insert(site.to_string(), cell.kind.clone());
        for (pin, net) in &cell.inputs {
            paths.insert(format!("{site}.{pin}"), sources[net].clone());
        }
    }
    let mut bit = 0;
    for segment in 0..6 {
        for lane in 0..if segment == 0 { 3 } else { 4 } {
            let sum = format!("add{segment}.Q{lane}");
            let next = if 6_000_000u32 & (1 << bit) != 0 {
                assert_eq!(paths[&format!("clear{bit}")], "truth:0100");
                assert_eq!(paths[&format!("clear{bit}.I0")], sum);
                assert_eq!(paths[&format!("clear{bit}.I1")], "terminal.O");
                format!("clear{bit}.O")
            } else {
                sum
            };
            assert_eq!(paths[&format!("reg{bit}.D")], next);
            bit += 1;
        }
    }
    assert_eq!(bit, 23);
    paths
}

#[test]
fn a_word_clear_uses_only_the_ten_required_masks() {
    let part = compile(PART).unwrap();
    let old = deliver(&part, SOURCE, 3).unwrap();
    assert_eq!(old.image, [8, 0]);
    let expected = connections(&part, &old);
    let whole = SOURCE.replace(
        "let keep: uint[23] = tick ? 2_388_607 : 8_388_607\n        next count = increment & keep",
        "next count = tick ? 0 : increment",
    );
    assert_ne!(whole, SOURCE);
    for key in [3, 0, 1, 2] {
        let result = deliver(&part, &whole, key).unwrap();
        let label = if key == 3 {
            "guarded-"
        } else {
            "guarded-access-"
        };
        assert!(
            result.mapping.contains(label),
            "KEY={key}: {}",
            result.mapping
        );
        assert_eq!(result.image, (1u16 << key).to_le_bytes());
        assert_eq!(connections(&part, &result), expected, "KEY={key}");
    }
    for wrong in [
        whole.replace("count +% 1", "count +% 2"),
        whole.replace("bit_at(count, 22)", "bit_at(count, 21)"),
    ] {
        assert_ne!(wrong, whole);
        assert!(deliver(&part, &wrong, 3).is_err());
    }
    let restored = deliver(&part, &whole, 3).unwrap();
    assert_eq!(restored.image, old.image);
    assert_eq!(connections(&part, &restored), expected);
}
