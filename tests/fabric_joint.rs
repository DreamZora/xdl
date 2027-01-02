//! Independent capacity oracle and fault injections for the public XLR-like
//! pressure fixture. These are synthetic switches, not a commercial device.
use serde_json::{json, Value};
use xumi::fabric::{
    joint::{solve_with_report, verify, SearchReport},
    Cell, Circuit, Device, Edge, Graph, Layout, Net, PinMap, Site, Wire, Write,
};

struct Case {
    circuit: Circuit,
    device: Device,
    graph: Graph,
    pins: PinMap,
    bindings: Value,
}

impl Case {
    fn new(pools: Value) -> Self {
        Self {
            circuit: Circuit::default(),
            device: Device {
                schema: 2,
                switches_sha256: String::new(),
                timing: Default::default(),
                part: "line".into(),
                package: "pads".into(),
                revision: "1".into(),
                lut_inputs: 2,
                wires: 9,
                bits: 16,
                ones: vec![],
                sites: vec![],
                recipe: serde_json::from_value(json!({
                    "order":"msb", "crc":"ccitt_false", "frames":[{"source":[0,2]}]
                }))
                .unwrap(),
            },
            graph: Graph {
                edges: vec![vec![]; 9],
                writes: vec![],
            },
            pins: PinMap::new(),
            bindings: json!({"pools":pools,"sites":[],"switches":[]}),
        }
    }

    fn site(&mut self, mut site: Site, claims: Value) {
        site.resources.push(self.device.sites.len() as u32);
        self.bindings["sites"].as_array_mut().unwrap().push(json!({
            "name":site.name, "claims":claims
        }));
        self.device.sites.push(site);
    }

    fn pad(&mut self, name: &str, kind: &str, wire: Wire, net: Net) {
        let mut cell = Cell {
            name: name.into(),
            kind: kind.into(),
            ..Cell::default()
        };
        let pin = if kind == "input" {
            cell.outputs.insert("O".into(), net);
            "O"
        } else {
            cell.inputs.insert("I".into(), net);
            "I"
        };
        self.circuit.cells.push(cell);
        self.pins.insert(name.into(), name.into());
        self.site(
            Site {
                name: name.into(),
                kind: kind.into(),
                pad: Some(name.into()),
                pins: [(pin.into(), wire)].into(),
                ..Site::default()
            },
            json!({}),
        );
    }

    fn arc(&mut self, from: Wire, to: Wire, writes: &[Write], claims: Value) {
        let row = &mut self.graph.edges[from as usize];
        self.bindings["switches"]
            .as_array_mut()
            .unwrap()
            .push(json!({
                "name": format!("sw_{from}_{to}_{}",row.len()),
                "from":from, "to":to, "index":row.len(), "claims":claims
            }));
        row.push(Edge {
            to,
            start: self.graph.writes.len() as u32,
            count: writes.len() as u32,
            delay_ps: 7,
            invert: false,
        });
        self.graph.writes.extend_from_slice(writes);
    }

    fn solve(&self) -> Result<SearchReport, String> {
        solve_with_report(
            &self.circuit,
            &self.device,
            &self.graph,
            &self.pins,
            &self.bindings,
            1,
        )
    }

    fn used(&self, layout: &Layout) -> Result<u64, String> {
        Ok(verify(
            &self.circuit,
            &self.device,
            &self.graph,
            layout,
            &self.bindings,
        )?["A"])
    }
}

// When a channel is unnecessary, both ends are on the same conductor.
// X feeds two actual loads (tap and the logic input) through one trunk.
fn pressure(capacity: u64, x: bool, y: bool, movable: bool, exclude: bool) -> Case {
    let mut c = Case::new(json!({"A":capacity,"B":1,"LY":1}));
    c.pad("a", "input", 0, 0);
    c.pad("b", "input", 4, 1);
    c.pad("tap", "output", if x { 2 } else { 0 }, 0);
    c.pad("q", "output", 7, 2);
    c.circuit.cells.push(Cell {
        name: "L".into(),
        kind: "lut".into(),
        inputs: [("I0".into(), 0), ("I1".into(), 1)].into(),
        outputs: [("O".into(), 2)].into(),
        params: vec![0, 1, 1, 0],
    });
    for location in ["A", "B"] {
        if location == "B" && !movable {
            continue;
        }
        let mut claims = json!({(location):1});
        if location == "A" && exclude {
            claims["LY"] = json!(1);
        }
        c.site(
            Site {
                name: location.into(),
                kind: "lut".into(),
                pins: [
                    ("I0".into(), if x { 3 } else { 0 }),
                    ("I1".into(), if y { 5 } else { 4 }),
                    ("O".into(), 6),
                ]
                .into(),
                params: vec![vec![11], vec![13], vec![15], vec![17]],
                ..Site::default()
            },
            claims,
        );
    }
    c.arc(0, 1, &[1], json!({"A":1}));
    c.arc(1, 2, &[3], json!({}));
    c.arc(1, 3, &[5], json!({}));
    c.arc(4, 5, &[7], json!({"A":1,"LY":1}));
    c.arc(6, 7, &[9], json!({}));
    c
}

#[test]
fn every_capacity_location_and_channel_combination_matches_the_oracle() {
    for capacity in 1..=3 {
        for mask in 0..16 {
            let (x, y, movable, exclude) =
                (mask & 1 != 0, mask & 2 != 0, mask & 4 != 0, mask & 8 != 0);
            let c = pressure(capacity, x, y, movable, exclude);
            let expected: Vec<_> = ["A", "B"]
                .into_iter()
                .filter_map(|place| {
                    let at_a = place == "A";
                    let units = u64::from(x) + u64::from(y) + u64::from(at_a);
                    (units <= capacity && (at_a || movable) && !(at_a && y && exclude))
                        .then_some((place, units))
                })
                .collect();
            if expected.is_empty() {
                assert!(c.solve().unwrap_err().contains("no feasible"));
                continue;
            }
            let result = c.solve().unwrap();
            assert!(result.exhaustive);
            let actual: Vec<_> = result
                .layouts
                .iter()
                .map(|layout| {
                    assert_eq!(layout.routes[&0].len(), if x { 3 } else { 0 });
                    assert_eq!(layout.routes[&1].len(), usize::from(y));
                    assert_eq!(layout.routes[&2].len(), 1);
                    (
                        c.device.sites[layout.sites[4]].name.as_str(),
                        c.used(layout).unwrap(),
                    )
                })
                .collect();
            assert_eq!(actual, expected, "capacity={capacity} mask={mask}");
            if mask == 7 && capacity == 2 {
                assert!(result.conflicts.iter().any(|s| s.contains("pool A")));
            }
        }
    }
}

#[test]
fn checker_recounts_the_original_problem_and_all_energized_switches() {
    let mut c = pressure(3, true, true, false, false);
    let layout = c.solve().unwrap().layouts.pop().unwrap();
    assert!(verify(&c.circuit, &c.device, &c.graph, &layout, &Value::Null).is_err());
    c.bindings["pools"]["A"] = json!(2);
    assert!(c.used(&layout).unwrap_err().contains("pool A"));
    c.bindings["pools"]["A"] = json!(3);
    c.arc(4, 8, &[25], json!({"A":1})); // unrequested, but driven if enabled
    c.device.ones = vec![12];
    assert!(c.solve().unwrap_err().contains("pool A"));
    c.device.ones.clear();
    assert_eq!(c.used(&layout).unwrap(), 3);
    c.arc(4, 3, &[27], json!({})); // default short into the other input
    c.device.ones = vec![13];
    assert!(c.solve().unwrap_err().contains("unintended switch"));
    c.device.sites[0].writes = vec![26];
    assert_eq!(c.used(&layout).unwrap(), 3);
    let mut broken = layout.clone();
    broken.routes.get_mut(&0).unwrap().pop();
    assert!(c.used(&broken).is_err());
    c.bindings["switches"][0]["to"] = json!(8);
    assert!(c.used(&layout).unwrap_err().contains("switch binding"));
}

#[test]
fn rolling_back_a_branch_preserves_trunk_ownership_and_configuration() {
    let mut c = Case::new(json!({"A":1}));
    c.pad("d", "input", 0, 0);
    c.pad("left", "output", 2, 0);
    c.pad("right", "output", 5, 0);
    c.arc(0, 1, &[1], json!({"A":1}));
    c.arc(1, 2, &[3], json!({"A":1}));
    // Try the following alternatives in order: same trunk but opposite bit;
    // separate exit (full); compatible shared exit; independent bypass.
    c.arc(1, 3, &[0, 7], json!({}));
    c.arc(3, 5, &[5], json!({"A":1}));
    c.arc(1, 4, &[9], json!({}));
    c.arc(4, 5, &[11], json!({"A":1}));
    c.arc(1, 6, &[13], json!({"A":1}));
    c.arc(6, 5, &[15], json!({}));
    c.arc(1, 7, &[17], json!({}));
    c.arc(7, 5, &[19], json!({}));
    for id in [0, 1, 3, 6] {
        c.bindings["switches"][id]["share"] = json!("exit");
    }
    c.bindings["sites"][2]["share"] = json!("exit");
    c.bindings["sites"][2]["claims"] = json!({"A":1});
    let alternatives = c.solve().unwrap();
    assert!(alternatives.exhaustive);
    assert!(alternatives
        .conflicts
        .iter()
        .any(|s| s.contains("pool A capacity 1, used 1")));
    assert!(alternatives.conflicts.iter().any(|s| s.contains("bit 0")));
    assert_eq!(alternatives.layouts.len(), 2);
    for (layout, exit) in alternatives.layouts.iter().zip([6, 7]) {
        assert_eq!(c.used(layout).unwrap(), 1);
        let route = &layout.routes[&0];
        assert_eq!(route.len(), 4);
        assert!(route.contains(&(0, 0)) && route.contains(&(1, 0)) && route.contains(&(exit, 0)));
    }
    // Two inversions preserve the signal at the sink but not at the exit.
    c.graph.edges[1][3].invert = true;
    c.graph.edges[6][0].invert = true;
    assert_eq!(c.solve().unwrap().layouts.len(), 1);
    assert!(c
        .used(&alternatives.layouts[0])
        .unwrap_err()
        .contains("polarity"));
    c.graph.edges[6][0].invert = false;
    assert!(c
        .used(&alternatives.layouts[0])
        .unwrap_err()
        .contains("inverted"));
    c.graph.edges[1][3].invert = false;
    assert_eq!(c.solve().unwrap().layouts.len(), 2);
}

#[test]
fn route_through_must_agree_with_the_low_half_of_the_truth_table() {
    let mut c = pressure(3, true, true, false, false);
    c.graph.writes.extend([10, 13]); // logic rows zero and one
    c.graph.edges[4][0].start = 5;
    c.graph.edges[4][0].count = 3;
    c.graph.writes.push(7);
    assert_eq!(c.solve().unwrap().layouts.len(), 1);
    c.circuit.cells[4].params[0] = 1;
    assert!(c.solve().unwrap_err().contains("configuration bit 5"));
    c.arc(4, 8, &[21], json!({}));
    c.arc(8, 5, &[23], json!({}));
    let layout = c.solve().unwrap().layouts.pop().unwrap();
    assert_eq!(layout.routes[&1].len(), 2);
    c.device.sites[0].writes = vec![20];
    assert!(c.solve().is_err());
    c.device.sites[0].writes.clear();
    c.circuit.cells[4].params[0] = 0;
    assert_eq!(c.solve().unwrap().layouts.len(), 2);
}

#[test]
fn different_nets_cannot_share_an_exit_or_write_opposite_settings_in_either_order() {
    let mut c = pressure(3, true, true, false, false);
    c.bindings["switches"][3]["claims"] = json!({"A":1});
    for id in [0, 3] {
        c.bindings["switches"][id]["share"] = json!("spur");
    }
    assert!(c.solve().unwrap_err().contains("share spur"));
    c.bindings["switches"][3]["share"] = json!("other");
    c.graph.writes.extend([1, 25, 7, 25]);
    c.graph.edges[0][0].start = 5;
    c.graph.edges[0][0].count = 2;
    c.graph.edges[4][0].start = 7;
    c.graph.edges[4][0].count = 2;
    for net in [0, 9] {
        c.circuit.cells[0].outputs.insert("O".into(), net);
        c.circuit.cells[2].inputs.insert("I".into(), net);
        c.circuit.cells[4].inputs.insert("I0".into(), net);
        let layout = c.solve().unwrap().layouts.pop().unwrap();
        c.graph.writes[8] = 24;
        assert!(c.solve().unwrap_err().contains("configuration bit 12"));
        assert!(c.used(&layout).unwrap_err().contains("bit 12"));
        c.graph.writes[8] = 25;
        assert_eq!(c.used(&layout).unwrap(), 3);
    }
}

#[test]
fn a_larger_search_budgets_trials_without_claiming_infeasibility() {
    let mut c = pressure(2, true, true, false, false);
    c.device.bits = (1 << 20) + 1;
    let error = c.solve().unwrap_err();
    assert!(error.contains("budget exhausted") && !error.contains("no feasible"));
    c.bindings["pools"]["A"] = json!(3);
    let result = c.solve().unwrap();
    assert!(!result.exhaustive);
    assert_eq!(c.used(&result.layouts[0]).unwrap(), 3);
}

// The wire contract here is independent of the search, layout and report.
// Read the selected location, check each pass gate and exercise every row.
fn replay(image: &[u8], expected_b: bool) {
    let &[byte] = image else {
        panic!("expected one complete byte")
    };
    assert_eq!(byte & 1 != 0, expected_b);
    let x = byte & 8 != 0;
    let y = byte & 4 != 0;
    let q = byte & 2 != 0;
    for a in 0u8..=1 {
        for b in 0u8..=1 {
            let tap = x.then_some(a);
            let row = tap.zip(y.then_some(b)).map(|(i, j)| i + 2 * j);
            let result = row.filter(|_| q).map(|r| (byte >> (7 - r)) & 1);
            assert_eq!((tap, result), (Some(a), Some(a ^ b)));
        }
    }
}

#[test]
fn every_profile_preserves_fanout_and_changes_location_only_when_legal() {
    use std::{fs, process::Command};
    let root = std::env::temp_dir().join(format!("xumi-joint-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    fs::write(
        root.join("pressure.xum"),
        include_str!("../experiments/stage188/pressure.xum"),
    )
    .unwrap();
    fs::write(
        root.join("pins.json"),
        include_str!("../experiments/stage188/pins.json"),
    )
    .unwrap();
    let original = include_str!("../experiments/stage188/pressure/device.toml");
    let overfull = original.replace("A = 2", "A = 1");
    let (before, channel_y) = original.split_once("name = \"channel_y\"").unwrap();
    let relocated = format!(
        "{}name = \"channel_y\"{}",
        before.replace("A = 2", "A = 3"),
        channel_y.replacen("claims = {A = 1}", "claims = {A = 1, B = 1}", 1)
    );
    for (step, data, selected_b) in [
        ("initial", original, Some(true)),
        ("overfull", overfull.as_str(), None),
        ("relocated", relocated.as_str(), Some(false)),
        ("recovered", original, Some(true)),
    ] {
        fs::write(root.join("part/device.toml"), data).unwrap();
        for goal in ["area", "balanced", "timing"] {
            for level in 1..=3 {
                let opt = format!("{goal}-{level}");
                let out = format!("{step}-{opt}");
                let run = Command::new(env!("CARGO_BIN_EXE_xumi"))
                    .current_dir(&root)
                    .args([
                        "implement",
                        "pressure.xum",
                        "--pins",
                        "pins.json",
                        "--device-data",
                        "part",
                        "--opt",
                        &opt,
                        "--out",
                        &out,
                    ])
                    .output()
                    .unwrap();
                let stderr = String::from_utf8_lossy(&run.stderr);
                assert_eq!(
                    run.status.success(),
                    selected_b.is_some(),
                    "{out}: {stderr}"
                );
                if let Some(expected_b) = selected_b {
                    replay(
                        &fs::read(root.join(out).join("image.bit")).unwrap(),
                        expected_b,
                    );
                } else {
                    assert!(stderr.contains("pool A"), "{out}: {stderr}");
                    assert!(!root.join(out).exists());
                }
            }
        }
    }
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn an_enabled_loop_is_not_a_tree_even_when_the_polarity_matches() {
    let mut c = Case::new(json!({"A":1}));
    c.pad("d", "input", 0, 0);
    c.pad("y", "output", 1, 0);
    c.arc(0, 1, &[1], json!({}));
    c.arc(1, 0, &[3], json!({}));
    let good = c.solve().unwrap().layouts.pop().unwrap();
    c.device.ones.push(1);
    assert!(c
        .used(&good)
        .unwrap_err()
        .contains("multiple energized paths"));
    c.device.ones.clear();
    assert_eq!(c.solve().unwrap().layouts[0].routes, good.routes);
}

#[test]
fn fixed_islands_do_not_spend_the_search_budget_permuting_unreachable_sites() {
    let lanes = |cut: bool, reverse: bool, invert: bool| {
        let mut c = Case::new(json!({"A": 10}));
        c.device.wires = 50;
        c.device.bits = 32;
        c.device.recipe = serde_json::from_value(json!({
            "order":"msb", "crc":"ccitt_false", "frames":[{"source":[0,4]}]
        }))
        .unwrap();
        c.graph.edges.resize(50, vec![]);
        for i in 0..10 {
            let w = 5 * i;
            c.pad(&format!("source{i}"), "input", w, i as usize);
            c.pad(&format!("sink{i}"), "output", w + 4, i as usize + 10);
            c.arc(w, w + 1, &[6 * i + 1], json!({}));
            c.graph.edges[w as usize][0].invert = true;
            if i != 4 || !cut {
                let (a, b) = if i == 4 && reverse {
                    (w + 2, w + 1)
                } else {
                    (w + 1, w + 2)
                };
                c.arc(a, b, &[6 * i + 3], json!({}));
                c.graph.edges[a as usize][0].invert = i != 4 || !invert;
            }
            c.arc(w + 3, w + 4, &[6 * i + 5], json!({}));
        }
        for i in 0..10 {
            c.circuit.cells.push(Cell {
                name: format!("inv{i}"),
                kind: "truth:10".into(),
                inputs: [("I0".into(), i)].into(),
                outputs: [("O".into(), i + 10)].into(),
                ..Cell::default()
            });
            let w = 5 * (9 - i as u32);
            c.site(
                Site {
                    name: format!("place{w}"),
                    kind: "truth:10".into(),
                    pins: [("I0".into(), w + 2), ("O".into(), w + 3)].into(),
                    ..Site::default()
                },
                json!({"A":1}),
            );
        }
        c
    };
    let check = || {
        let c = lanes(false, false, false);
        let report = c.solve().unwrap();
        assert!(report.exhaustive);
        assert_eq!(report.layouts.len(), 1);
        let layout = report.layouts.into_iter().next().unwrap();
        assert_eq!(c.used(&layout).unwrap(), 10);
        for i in 0..10 {
            assert_eq!(layout.sites[20 + i], 29 - i);
            assert_eq!(layout.routes[&i].len(), 2);
            assert_eq!(layout.routes[&(i + 10)].len(), 1);
        }
        let bits = c
            .device
            .configure(&c.graph, &c.circuit, &c.pins, &layout)
            .unwrap();
        let image = xumi::fabric::encode::encode(&bits, &c.device.recipe).unwrap();
        assert_eq!(image, [255, 255, 255, 252]);
        layout
    };
    let first = check();
    for broken in [
        lanes(true, false, false),
        lanes(false, true, false),
        lanes(false, false, true),
    ] {
        assert!(broken.solve().unwrap_err().contains("no feasible"));
        assert!(broken.used(&first).is_err());
    }
    let restored = check();
    assert_eq!(first.sites, restored.sites);
    assert_eq!(first.routes, restored.routes);
}

// All odd stages precede all even stages in the input. Placing the odd
// stages independently admits 9! permutations even after fixing both ends.
// Only one ordering connects the intervening stages in the right direction.
#[test]
fn unplaced_neighbors_constrain_the_order_of_a_long_chain() {
    let chain = |reverse: bool| {
        let mut c = Case::new(json!({"A": 20}));
        c.device.wires = 23;
        c.graph.edges.resize(23, vec![]);
        c.pad("source", "input", 0, 0);
        c.pad("sink", "output", 21, 20);
        for i in (0..20).step_by(2).chain((1..20).step_by(2)) {
            c.circuit.cells.push(Cell {
                name: format!("stage{i}"),
                kind: "truth:10".into(),
                inputs: [("I0".into(), i)].into(),
                outputs: [("O".into(), i + 1)].into(),
                ..Cell::default()
            });
        }
        for i in (0..20).rev() {
            c.site(
                Site {
                    name: format!("place{i}"),
                    kind: "truth:10".into(),
                    pins: [
                        ("I0".into(), i + u32::from(i >= 10)),
                        ("O".into(), i + 1 + u32::from(i >= 10)),
                    ]
                    .into(),
                    ..Site::default()
                },
                json!({"A":1}),
            );
        }
        c.arc(10, 22, &[1], json!({}));
        let (from, to) = if reverse { (11, 22) } else { (22, 11) };
        c.arc(from, to, &[3], json!({}));
        c
    };
    let c = chain(false);
    let report = c.solve().unwrap();
    assert!(report.exhaustive);
    assert_eq!(report.layouts.len(), 1);
    let layout = &report.layouts[0];
    assert_eq!(c.used(layout).unwrap(), 20);
    for i in 0..20 {
        assert_eq!(layout.sites[2 + i / 2 + (i % 2) * 10], 21 - i);
    }
    assert_eq!(layout.routes[&10].len(), 2);
    let broken = chain(true);
    assert!(broken.solve().is_err());
    assert!(broken.used(layout).is_err());
}
