//! Cross-check each choice before it can affect the next cell, including
//! unsuccessful placement attempts. No observers are compiled into the CLI.
use super::*;
use crate::fabric::{pnr, Edge};
use serde::Serialize;
use serde_json::json;
use std::cell::RefCell;

#[derive(Default, Serialize)]
pub(super) struct Work {
    pub(super) attempts: usize,
    cells: usize,
    full: usize,
    full_checks: usize,
    pub(super) evaluated: usize,
    pub(super) checks: usize,
}

thread_local! {
    static WORK: RefCell<Work> = RefCell::default();
}

pub(super) fn count(f: impl FnOnce(&mut Work)) {
    WORK.with_borrow_mut(f);
}

fn take_work() -> Work {
    WORK.with(RefCell::take)
}

// Keep the old scan in device order. Neither bucket membership nor bounds
// participate in the reference calculation.
pub(super) fn compare(
    occupied: &Occupied,
    cell: &Cell,
    device: &Device,
    candidates: &Candidates,
    goal: Point,
    seed: u64,
    actual: &Option<(usize, Vec<Write>)>,
) {
    let pad = &device.sites[candidates.indices[0]].pad;
    let mut full = 0;
    let mut checks = 0;
    let mut expected = None;
    let mut limit = f64::INFINITY;
    for (index, site) in device.sites.iter().enumerate() {
        if site.kind != cell.kind || &site.pad != pad {
            continue;
        }
        full += 1;
        let (x, y) = position(site);
        let load = occupied
            .pressure
            .get(&(site.x, site.y))
            .copied()
            .unwrap_or(0);
        let jitter = (mix(seed ^ index as u64) >> 48) as f64 / 32768.0;
        let cost = (x - goal.0).abs() + (y - goal.1).abs() + load as f64 / 3.0 + jitter;
        if cost >= limit {
            continue;
        }
        checks += 1;
        if let Some(writes) = occupied.compatible(cell, site) {
            expected = Some((index, writes));
            limit = cost;
        }
    }
    assert_eq!(full, candidates.indices.len());
    assert_eq!(
        actual, &expected,
        "cell {} goal {goal:?} seed {seed}",
        cell.name
    );
    count(|work| {
        work.cells += 1;
        work.full += full;
        work.full_checks += checks;
    });
}

fn fabric(n: u32) -> Device {
    Device {
        schema: 1,
        part: "array".into(),
        package: "pins".into(),
        revision: "1".into(),
        switches_sha256: String::new(),
        lut_inputs: 2,
        wires: 3,
        bits: 8,
        ones: vec![],
        sites: (0..n)
            .map(|i| Site {
                name: format!("tap{i}"),
                kind: "tap".into(),
                x: (i as i32 % 32 - 16) * 4,
                y: (i as i32 / 32 - 10) * 4,
                resources: vec![i],
                pins: [("CLK".into(), 1)].into(),
                ..Site::default()
            })
            .collect(),
        recipe: serde_json::from_value(json!({
            "order":"msb", "crc":"ccitt_false", "frames":[{"source":[0,1]}]
        }))
        .unwrap(),
        timing: Default::default(),
    }
}

fn tap(i: usize) -> Cell {
    Cell {
        name: format!("load{i}"),
        kind: "tap".into(),
        inputs: [("CLK".into(), 7)].into(),
        ..Cell::default()
    }
}

fn index(device: &Device, demand: usize) -> Candidates {
    let mut candidates = Candidates::default();
    candidates.indices.extend(0..device.sites.len());
    candidates.demand = demand;
    candidates.prepare(&device.sites);
    candidates
}

#[test]
fn equal_lower_bound_can_win_by_original_site_order() {
    take_work();
    let seed = 0u64.wrapping_sub(0x9e3779b97f4a7c15);
    assert_eq!(mix(seed), 0);
    let jitter = (mix(seed ^ 1) >> 48) as f64 / 32768.0;
    assert!(jitter > 0.0);
    let target = (4.0 - jitter) / 2.0;
    for vertical in [false, true] {
        let mut device = fabric(64);
        for (i, site) in device.sites.iter_mut().enumerate() {
            let axis = match i {
                0 => 4,
                1 => 0,
                _ => 100 + i as i32,
            };
            (site.x, site.y) = if vertical { (0, axis) } else { (axis, 0) };
        }
        let candidates = index(&device, 4);
        let goal = if vertical {
            (0.0, target)
        } else {
            (target, 0.0)
        };
        let mut occupied = Occupied::default();
        let choose = |state: &Occupied| {
            state
                .choose(&tap(0), &device, &candidates, goal, seed)
                .unwrap()
                .0
        };
        assert_eq!(choose(&occupied), 0);
        occupied.resources.insert(0);
        assert_eq!(choose(&occupied), 1);
        occupied.resources.remove(&0);
        assert_eq!(choose(&occupied), 0);
    }
    assert_eq!(take_work().evaluated, 12);
}

#[test]
fn spaced_targets_at_85_percent_only_score_one_site_per_cell() {
    take_work();
    let device = fabric(640);
    let candidates = index(&device, 544);
    let mut state = Occupied::default();
    for i in 0..544 {
        let expected = (i * 37) % 640;
        let goal = position(&device.sites[expected]);
        let cell = tap(i);
        let (chosen, writes) = state
            .choose(&cell, &device, &candidates, goal, i as u64)
            .unwrap();
        assert_eq!(chosen, expected);
        state.bind(
            &Graph::default(),
            &cell,
            &device.sites[chosen],
            writes,
            None,
        );
    }
    let work = take_work();
    assert_eq!(
        (work.full, work.evaluated, work.checks),
        (348_160, 544, 544)
    );
}

#[test]
fn crowded_tiles_match_the_scan_through_exhaustion() {
    let mut device = fabric(96);
    for (i, site) in device.sites.iter_mut().enumerate() {
        site.x = i as i32 % 8 - 4;
        site.y = i as i32 / 24 - 2;
    }
    let candidates = index(&device, 97);
    let mut state = Occupied::default();
    for i in 0..96 {
        let cell = tap(i);
        let goal = (i as f64 / 11.0 - 5.125, 0.125 - i as f64 / 49.0);
        let (chosen, writes) = state
            .choose(&cell, &device, &candidates, goal, mix(i as u64))
            .unwrap();
        state.bind(
            &Graph::default(),
            &cell,
            &device.sites[chosen],
            writes,
            None,
        );
    }
    assert!(state
        .choose(&tap(96), &device, &candidates, (0.0, 0.0), 0)
        .is_err());
}

#[test]
fn only_distant_clock_taps_respect_shared_resources_phase_and_configuration() {
    let mut device = fabric(69);
    device.sites[0] = Site {
        name: "source".into(),
        kind: "clock".into(),
        pad: Some("P".into()),
        pins: [("O".into(), 0)].into(),
        resources: vec![0],
        writes: vec![1],
        ..Site::default()
    };
    for (i, site) in device.sites.iter_mut().enumerate().skip(1) {
        site.x = i as i32;
        site.writes = vec![1];
        match i {
            1..=24 => site.writes[0] = 0,
            25..=48 => site.resources[0] = 0,
            49..=64 => *site.pins.get_mut("CLK").unwrap() = 2,
            _ => site.x += 500_000,
        }
    }
    let mut circuit = Circuit {
        cells: vec![Cell {
            name: "clk".into(),
            kind: "clock".into(),
            outputs: [("O".into(), 7)].into(),
            ..Cell::default()
        }],
    };
    circuit.cells.extend((0..4).map(tap));
    let edge = |to, start, invert| Edge {
        to,
        start,
        count: 1,
        delay_ps: 19,
        invert,
    };
    let graph = Graph {
        edges: vec![vec![edge(1, 0, false), edge(2, 1, true)], vec![], vec![]],
        writes: vec![3, 5],
    };
    let pins = PinMap::from([("clk".into(), "P".into())]);
    let solve = |device: &Device| pnr::place_route(&circuit, device, &graph, &pins, 41);
    let layout = solve(&device).unwrap();
    let mut chosen = layout.sites.clone();
    chosen.sort_unstable();
    assert_eq!(chosen, [0, 65, 66, 67, 68]);
    assert_eq!(layout.routes[&7], [(0, 0)]);
    let bits = device.configure(&graph, &circuit, &pins, &layout).unwrap();
    assert_eq!(bits, [1, 1, 0, 0, 0, 0, 0, 0]);

    for (site, error) in [(1, "conflicting configuration"), (25, "already occupied")] {
        let mut wrong = layout.clone();
        wrong.sites[1] = site;
        assert!(device
            .configure(&graph, &circuit, &pins, &wrong)
            .unwrap_err()
            .contains(error));
    }

    device.sites[68].writes[0] = 0;
    assert!(solve(&device)
        .unwrap_err()
        .contains("no available tap site"));
    device.sites[68].writes[0] = 1;
    let restored = solve(&device).unwrap();
    assert_eq!(restored.sites, layout.sites);
    assert_eq!(restored.routes, layout.routes);
}

#[test]
#[ignore = "requires a checked device and three actual CLI deliveries"]
fn delivered_placement_work() {
    use std::{env, fs, path::PathBuf};
    let data = PathBuf::from(env::var_os("XUMI_FABRIC_DATA").unwrap());
    let run = PathBuf::from(env::var_os("XUMI_PLACEMENT_RUN").unwrap());
    let (device, graph) = Device::read(
        &fs::read(data.join("device.json")).unwrap(),
        &fs::read(data.join("switches.bin")).unwrap(),
    )
    .unwrap();
    let incoming = pnr::Incoming::new(&graph);
    let constraints: serde_json::Value =
        serde_json::from_slice(&fs::read(run.join("inputs/pins.json")).unwrap()).unwrap();
    let pins: PinMap = serde_json::from_value(constraints["pins"].clone()).unwrap();
    for seed in [1, 7, 41] {
        let chip = run.join("products").join(seed.to_string());
        let circuit: Circuit =
            serde_json::from_slice(&fs::read(chip.join("circuit.json")).unwrap()).unwrap();
        let layout =
            pnr::place_route_indexed(&circuit, &device, &graph, &pins, seed, &incoming).unwrap();
        assert_eq!(
            serde_json::to_vec(&layout).unwrap(),
            fs::read(chip.join("layout.json")).unwrap()
        );
        let work = take_work();
        assert!(work.cells >= circuit.cells.len() && work.evaluated < work.full);
        println!("\nplacement_work {}", json!({"seed":seed, "counts":work}));
    }
}
