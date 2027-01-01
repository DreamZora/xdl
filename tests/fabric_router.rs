//! The paths and byte values below follow directly from the switch tables,
//! independently of either solver's queue order or congestion heuristics.
use xumi::fabric::{
    pir::{Fabric, Mapping, Negotiated, Solver},
    pnr::BranchRouter,
    Cell, Circuit, Device, Edge, Graph, Layout, Net, PinMap, Site, Wire, Write,
};

struct Example {
    circuit: Circuit,
    device: Device,
    graph: Graph,
    pins: PinMap,
}

impl Example {
    fn new(wires: Wire) -> Self {
        Self {
            circuit: Circuit::default(),
            pins: PinMap::new(),
            graph: Graph {
                edges: vec![vec![]; wires as usize],
                writes: vec![],
            },
            device: Device {
                schema: 1,
                part: "crossing".into(),
                package: "fixed".into(),
                revision: "1".into(),
                switches_sha256: String::new(),
                lut_inputs: 2,
                wires,
                bits: 8,
                ones: vec![],
                sites: vec![],
                recipe: serde_json::from_value(serde_json::json!({
                    "order":"msb", "crc":"ccitt_false", "frames":[{"source":[0,1]}]
                }))
                .unwrap(),
                timing: Default::default(),
            },
        }
    }

    fn port(&mut self, wire: Wire, net: Net, source: bool) {
        let name = format!("p{wire}");
        let mut cell = Cell {
            name: name.clone(),
            kind: if source { "input" } else { "output" }.into(),
            ..Cell::default()
        };
        let pins = if source {
            &mut cell.outputs
        } else {
            &mut cell.inputs
        };
        pins.insert("pin".into(), net);
        self.circuit.cells.push(cell);
        self.pins.insert(name.clone(), name.clone());
        self.device.sites.push(Site {
            name: name.clone(),
            kind: if source { "input" } else { "output" }.into(),
            x: if wire < 67 {
                wire as i32
            } else {
                10000 + wire as i32
            },
            resources: vec![wire],
            pad: Some(name),
            pins: [("pin".into(), wire)].into(),
            ..Site::default()
        });
    }

    fn switch(&mut self, from: Wire, to: Wire, invert: bool, writes: &[Write]) {
        self.graph.edges[from as usize].push(Edge {
            to,
            start: self.graph.writes.len() as u32,
            count: writes.len() as u32,
            delay_ps: 10,
            invert,
        });
        self.graph.writes.extend(writes);
    }

    fn mapping<'a>(&'a self, fabric: &'a Fabric<'a>) -> Mapping<'a> {
        Mapping {
            circuit: &self.circuit,
            pins: &self.pins,
            fabric,
        }
    }

    fn image(&self, layout: &Layout) -> Result<Vec<u8>, String> {
        struct Proposal<'a>(&'a Layout);
        impl Solver for Proposal<'_> {
            fn propose(&self, _: &Mapping<'_>, _: u64) -> Result<Layout, String> {
                Ok(self.0.clone())
            }
        }
        let fabric = Fabric::new(&self.device, &self.graph);
        self.mapping(&fabric)
            .solve(&Proposal(layout), 1)?
            .verify()?
            .encode()
    }
}

#[test]
fn one_distant_selector_conflict_does_not_rebuild_64_loads() {
    let mut c = Example::new(73);
    c.port(0, 0, true);
    c.switch(0, 1, true, &[]); // Hardwired inverted trunk.
    for sink in 2..=64 {
        c.port(sink, 0, false);
        c.switch(1, sink, true, &[3]);
    }
    c.port(65, 0, false);
    c.switch(1, 65, true, &[1]);
    c.switch(1, 66, false, &[5]);
    c.switch(66, 65, true, &[5]);
    // No shared wires. Only the first of these nets opposes the shortcut.
    for (source, net, write) in [(67, 1, 0), (69, 2, 3), (71, 3, 3)] {
        c.port(source, net, true);
        c.port(source + 1, net, false);
        c.switch(source, source + 1, false, &[write]);
    }
    let detour = c.graph.edges[66].pop().unwrap();
    let blocked = Fabric::new(&c.device, &c.graph);
    let failure = |threads| {
        BranchRouter { threads }
            .propose(&c.mapping(&blocked), 7)
            .unwrap_err()
    };
    let error = failure(1);
    assert!(error.contains("routing budget exhausted"), "{error}");
    assert_eq!(failure(2), error);
    assert_eq!(failure(4), error);
    c.graph.edges[66].push(detour);

    let fabric = Fabric::new(&c.device, &c.graph);
    let problem = c.mapping(&fabric);
    for seed in [1, 7, 41] {
        let (layout, work) = BranchRouter { threads: 1 }
            .propose_with_stats(&problem, seed)
            .unwrap();
        assert_eq!(c.image(&layout).unwrap(), [0x60]); // Bits 1 and 2 only.
        assert_eq!(layout.routes[&0].len(), 66);
        assert!(layout.routes[&0].contains(&(66, 0)));
        assert_eq!(work.conflict_rounds, 1);
        assert_eq!(work.retained_edges, 64);
        assert!((68..=69).contains(&work.searched_sinks), "{work:?}");
        assert_eq!(work.whole_retries, 0);
        assert!(work.queue_pops > 0 && work.visited_edges > 0);
        for threads in [2, 4] {
            let (again, counts) = BranchRouter { threads }
                .propose_with_stats(&problem, seed)
                .unwrap();
            assert_eq!(layout.sites, again.sites);
            assert_eq!(layout.routes, again.routes);
            assert_eq!(work, counts);
            assert_eq!(c.image(&again).unwrap(), [0x60]);
        }
    }
}

#[test]
fn both_solvers_must_choose_the_legal_crossing_and_pass_original_checks() {
    let mut c = Example::new(7);
    for (source, net, sink) in [(0, 0, 5), (1, 1, 6)] {
        c.port(source, net, true);
        c.port(sink, net, false);
    }
    c.device.sites[1].x = 20_000;
    c.switch(0, 2, false, &[1]);
    c.switch(2, 5, false, &[3]);
    c.switch(1, 2, false, &[5]);
    c.switch(2, 6, false, &[7]);
    c.switch(0, 3, false, &[9]);
    c.switch(3, 4, false, &[11]);
    let branch = BranchRouter { threads: 2 };
    let solvers: [&dyn Solver; 2] = [&Negotiated, &branch];
    let blocked = Fabric::new(&c.device, &c.graph);
    for solver in solvers {
        assert!(solver.propose(&c.mapping(&blocked), 1).is_err());
    }

    c.switch(4, 5, false, &[13]);
    let fabric = Fabric::new(&c.device, &c.graph);
    let mut legal = vec![];
    // The complete product is two paths from wire 0 times one from 1.
    let short = vec![(0, 0), (2, 0)];
    for path in [short.clone(), vec![(0, 1), (3, 0), (4, 0)]] {
        let layout = Layout {
            sites: vec![0, 1, 2, 3],
            routes: [(0, path), (1, vec![(1, 0), (2, 1)])].into(),
        };
        if c.image(&layout).is_ok() {
            legal.push(layout.routes);
        }
    }
    assert_eq!(legal.len(), 1);
    for solver in solvers {
        let layout = solver.propose(&c.mapping(&fabric), 1).unwrap();
        assert_eq!(layout.routes, legal[0]);
        let mut bad = layout.clone();
        bad.sites.swap(0, 2);
        assert!(c.image(&bad).unwrap_err().contains("pad"));
        bad = layout.clone();
        bad.routes.insert(0, short.clone());
        assert!(c.image(&bad).unwrap_err().contains("short"));
        bad = layout.clone();
        bad.routes.get_mut(&0).unwrap().pop();
        assert!(c.image(&bad).unwrap_err().contains("disconnected"));
        assert_eq!(c.image(&layout).unwrap(), [0x3e]); // Bits 2 through 6.
    }
}

#[test]
fn moving_a_sink_releases_the_old_prefix_and_a_failed_repair_is_reversible() {
    let mut c = Example::new(10);
    c.port(0, 0, true);
    c.port(6, 1, true);
    for sink in [2, 3, 5, 7] {
        c.port(sink, 0, false);
    }
    c.switch(0, 1, true, &[]);
    c.switch(1, 2, true, &[11]);
    c.switch(1, 3, true, &[11]);
    c.switch(1, 4, false, &[1]);
    c.switch(4, 5, true, &[3]);
    c.switch(1, 7, true, &[15]);
    c.switch(6, 4, true, &[7]);
    c.switch(4, 7, true, &[9]);
    c.switch(1, 8, false, &[5]);
    c.switch(8, 9, false, &[5]);
    let router = BranchRouter { threads: 2 };
    let fabric = Fabric::new(&c.device, &c.graph);
    let previous = router.propose(&c.mapping(&fabric), 7).unwrap();
    let original = c.image(&previous).unwrap();
    let mut changed = c.circuit.clone();
    changed
        .cells
        .last_mut()
        .unwrap()
        .inputs
        .insert("pin".into(), 1);
    let moved = Mapping {
        circuit: &changed,
        ..c.mapping(&fabric)
    };
    assert!(router
        .repair(&moved, &previous, 7)
        .unwrap_err()
        .contains("budget"));
    assert_eq!(c.image(&previous).unwrap(), original);

    c.switch(9, 5, true, &[5]);
    let fabric = Fabric::new(&c.device, &c.graph);
    let moved = Mapping {
        circuit: &changed,
        ..c.mapping(&fabric)
    };
    let (next, work) = router.repair(&moved, &previous, 7).unwrap();
    assert_eq!((work.reused_edges, work.reused_sinks), (5, 3));
    assert!(work.retained_edges >= 3);
    assert_eq!(next.routes[&1], [(6, 0), (4, 1)]);
    assert!(!next.routes[&0].contains(&(1, 2)));
    assert!(next.routes[&0].contains(&(9, 0)));
    let fresh = c
        .device
        .configure(&c.graph, &changed, &c.pins, &next)
        .unwrap();
    assert_eq!(fresh, [0, 0, 1, 1, 1, 1, 0, 0]);
    let (again, reuse) = router.repair(&moved, &next, 7).unwrap();
    assert_eq!(again.routes, next.routes);
    assert_eq!(reuse.searched_sinks, 0);
    let mut stale = next.clone();
    stale.routes.get_mut(&1).unwrap()[0].1 = 1;
    assert!(router
        .repair(&moved, &stale, 7)
        .unwrap_err()
        .contains("unknown switch"));
    stale.routes.get_mut(&1).unwrap().remove(0);
    assert!(router
        .repair(&moved, &stale, 7)
        .unwrap_err()
        .contains("disconnected"));
    let (clean, _) = router.route(&moved, next.sites.clone(), 7).unwrap();
    assert_eq!(
        c.device
            .configure(&c.graph, &changed, &c.pins, &clean)
            .unwrap(),
        fresh
    );
}

#[test]
fn adding_one_sink_can_require_reopening_a_previously_legal_selector() {
    let mut c = Example::new(4);
    c.port(0, 0, true);
    c.port(2, 0, false);
    c.switch(0, 2, false, &[1]);
    c.switch(0, 1, false, &[3]);
    c.switch(1, 2, false, &[3]);
    c.switch(0, 3, false, &[0]);
    let router = BranchRouter { threads: 1 };
    let fabric = Fabric::new(&c.device, &c.graph);
    let mut input = router.propose(&c.mapping(&fabric), 1).unwrap();
    assert_eq!(c.image(&input).unwrap(), [0x80]);
    c.port(3, 0, false);
    input.sites.push(2);
    let fabric = Fabric::new(&c.device, &c.graph);
    let (layout, work) = router.repair(&c.mapping(&fabric), &input, 1).unwrap();
    assert_eq!(work.whole_retries, 1);
    assert_eq!(work.searched_sinks, 3);
    assert_eq!(c.image(&layout).unwrap(), [0x40]);
}

#[test]
fn a_committed_selector_prevents_a_later_wave_of_avoidable_repairs() {
    let mut c = Example::new(48);
    for net in 0..16 {
        let source = (3 * net) as Wire;
        c.port(source, net, true);
        c.port(source + 2, net, false);
        if net < 8 {
            c.switch(source, source + 2, false, &[1]);
        } else {
            c.switch(source, source + 2, false, &[0]);
            c.switch(source, source + 1, false, &[1]);
            c.switch(source + 1, source + 2, false, &[1]);
        }
    }
    let fabric = Fabric::new(&c.device, &c.graph);
    let problem = c.mapping(&fabric);
    let mut reference = None;
    for threads in [1, 2, 4, 8] {
        let (layout, work) = BranchRouter { threads }
            .propose_with_stats(&problem, 41)
            .unwrap();
        assert_eq!((work.searched_sinks, work.conflict_rounds), (16, 0));
        for net in 0..16 {
            assert_eq!(layout.routes[&net].len(), if net < 8 { 1 } else { 2 });
        }
        assert_eq!(c.image(&layout).unwrap(), [0x80]);
        let result = (layout.routes, work);
        if let Some(first) = &reference {
            assert_eq!(&result, first);
        } else {
            reference = Some(result);
        }
    }
}

#[test]
fn clearing_a_private_tree_does_not_clear_a_matching_site_write() {
    let mut c = Example::new(5);
    for net in 0..2 {
        let source = (2 * net) as Wire;
        c.port(source, net, true);
        c.port(source + 1, net, false);
    }
    c.device.sites[0].writes.push(3);
    c.switch(0, 1, false, &[3]);
    c.switch(2, 3, false, &[2]);
    c.switch(2, 4, false, &[5]);
    c.switch(4, 3, false, &[5]);
    let fabric = Fabric::new(&c.device, &c.graph);
    for threads in [1, 2] {
        let (layout, work) = BranchRouter { threads }
            .propose_with_stats(&c.mapping(&fabric), 1)
            .unwrap();
        assert_eq!(layout.routes[&1], [(2, 1), (4, 0)]);
        assert_eq!(work.conflict_rounds, 0);
        assert_eq!(c.image(&layout).unwrap(), [0x60]);
    }
}
