//! Storage comparison only. Both tables are built from the same validated
//! graph; neither substitutes for full delivery or independent readback.
use serde_json::json;
use std::collections::HashMap;
use std::hint::black_box;
use std::path::PathBuf;
use std::time::Instant;
use xumi::fabric::{pnr::Incoming, Device, Edge, Graph, Wire, Write};

enum Ids {
    Direct,
    Short(Vec<u16>),
    Wide(Vec<u32>),
}

// Both representations use source row offsets and columnar destinations.
// Direct entries own one write range; templates share a range and add a base.
struct Table {
    rows: Vec<u32>,
    to: Vec<Wire>,
    base: Vec<i32>,
    ids: Ids,
    flags: Vec<u32>,
    starts: Vec<u32>,
    values: Vec<i32>,
}

fn flags(edge: Edge) -> u32 {
    (u32::from(edge.invert) << 31) | edge.delay_ps
}

impl Table {
    fn build(graph: &Graph, count: usize, relative: bool) -> Self {
        let mut rows = Vec::with_capacity(graph.edges.len() + 1);
        let mut to = Vec::with_capacity(count);
        let mut base = Vec::with_capacity(if relative { count } else { 0 });
        let mut ids = Vec::with_capacity(base.capacity());
        let mut headers = Vec::with_capacity(if relative { 0 } else { count });
        let mut starts = Vec::with_capacity(headers.capacity() + 1);
        let mut values = Vec::with_capacity(if relative { 0 } else { graph.writes.len() });
        let mut dictionary = HashMap::new();
        let mut key = Vec::new();
        for row in &graph.edges {
            rows.push(u32::try_from(to.len()).unwrap());
            for &edge in row {
                to.push(edge.to);
                let writes = graph.settings(edge);
                if relative {
                    let origin = (writes.first().copied().unwrap_or(0) & !1) as i32;
                    base.push(origin);
                    key.clear();
                    key.push(flags(edge) as i32);
                    key.extend(writes.iter().map(|&w| w as i32 - origin));
                    if let Some(&id) = dictionary.get(&key) {
                        ids.push(id);
                        continue;
                    }
                    let id = u32::try_from(headers.len()).unwrap();
                    dictionary.insert(key.clone(), id);
                    ids.push(id);
                }
                headers.push(flags(edge));
                starts.push(u32::try_from(values.len()).unwrap());
                if relative {
                    values.extend_from_slice(&key[1..]);
                } else {
                    values.extend(writes.iter().map(|&w| w as i32));
                }
            }
        }
        rows.push(u32::try_from(to.len()).unwrap());
        starts.push(u32::try_from(values.len()).unwrap());
        let ids = if !relative {
            Ids::Direct
        } else if headers.len() <= usize::from(u16::MAX) + 1 {
            Ids::Short(ids.into_iter().map(|id| id as u16).collect())
        } else {
            Ids::Wide(ids)
        };
        Self {
            rows,
            to,
            base,
            ids,
            flags: headers,
            starts,
            values,
        }
    }

    fn entry(&self, n: usize) -> (Wire, u32, impl Iterator<Item = Write> + '_) {
        let (id, base) = match &self.ids {
            Ids::Direct => (n, 0),
            Ids::Short(ids) => (usize::from(ids[n]), self.base[n]),
            Ids::Wide(ids) => (ids[n] as usize, self.base[n]),
        };
        let values = &self.values[self.starts[id] as usize..self.starts[id + 1] as usize];
        (
            self.to[n],
            self.flags[id],
            values.iter().map(move |&delta| (base + delta) as u32),
        )
    }

    fn bytes(&self) -> usize {
        let columns = self.rows.len()
            + self.to.len()
            + self.base.len()
            + self.flags.len()
            + self.starts.len()
            + self.values.len();
        4 * columns
            + match &self.ids {
                Ids::Direct => 0,
                Ids::Short(ids) => 2 * ids.len(),
                Ids::Wide(ids) => 4 * ids.len(),
            }
    }

    fn verify(&self, graph: &Graph) {
        assert_eq!(self.rows.len(), graph.edges.len() + 1);
        for (wire, row) in graph.edges.iter().enumerate() {
            let start = self.rows[wire] as usize;
            assert_eq!(start + row.len(), self.rows[wire + 1] as usize);
            for (i, &edge) in row.iter().enumerate() {
                let (to, header, writes) = self.entry(start + i);
                assert_eq!(
                    (to, header),
                    (edge.to, flags(edge)),
                    "wire {wire}, switch {i}"
                );
                assert!(
                    writes.eq(graph.settings(edge).iter().copied()),
                    "wire {wire}, switch {i}"
                );
            }
        }
    }

    // Evaluate the same selectors at reset in either traversal order. Read
    // every write, including those after the first mismatched bit.
    fn scan(&self, bits: &[u8], incoming: Option<&Incoming<'_>>) -> usize {
        let mut enabled = 0;
        let mut visit = |n| {
            let (to, header, writes) = self.entry(n);
            let mut active = true;
            for w in writes {
                active &= bits[(w >> 1) as usize] == (w & 1) as u8;
            }
            let _ = black_box((to, header));
            enabled += usize::from(active);
        };
        if let Some(index) = incoming {
            for wire in 0..self.rows.len() - 1 {
                for &(from, id) in index.at(wire as Wire) {
                    visit((self.rows[from as usize] + id) as usize);
                }
            }
        } else {
            for n in 0..self.to.len() {
                visit(n);
            }
        }
        enabled
    }
}

#[test]
fn signed_offsets_preserve_low_bits_and_template_ids_widen() {
    let mut graph = Graph {
        edges: vec![vec![], vec![]],
        writes: vec![9, 2, 11, 19, 12, 21],
    };
    for (start, invert) in [(0, false), (3, false), (0, true)] {
        graph.edges[0].push(Edge {
            to: 1,
            start,
            count: 3,
            delay_ps: 0,
            invert,
        });
    }
    let compact = Table::build(&graph, 3, true);
    compact.verify(&graph);
    assert_eq!(compact.flags.len(), 2);
    assert_eq!(&compact.values[..3], &[1, -6, 3]);
    assert!(matches!(compact.ids, Ids::Short(_)));

    // Unique delays differentiate empty settings and cross the u16 boundary.
    for delay_ps in 1..=u32::from(u16::MAX) {
        graph.edges[0].push(Edge {
            to: 1,
            start: 0,
            count: 0,
            delay_ps,
            invert: false,
        });
    }
    let count = graph.edges[0].len();
    Table::build(&graph, count, false).verify(&graph);
    let wide = Table::build(&graph, count, true);
    assert!(matches!(wide.ids, Ids::Wide(_)));
    wide.verify(&graph);
}

#[test]
#[ignore = "requires an explicit XUMI_FABRIC_DATA directory; use --release"]
fn compare_device_tables() {
    let dir =
        PathBuf::from(std::env::var_os("XUMI_FABRIC_DATA").expect("missing device data path"));
    let (device, graph) = Device::read(
        &std::fs::read(dir.join("device.json")).unwrap(),
        &std::fs::read(dir.join("switches.bin")).unwrap(),
    )
    .unwrap();
    let index = Incoming::new(&graph);
    let mut bits = vec![0; device.bits as usize];
    for &addr in &device.ones {
        bits[addr as usize] = 1;
    }
    let (revision, edges, expected) = match (device.part.as_str(), device.package.as_str()) {
        ("hx1k", "tq144") => ("icestorm-20250207-xumi-2", 319904, (908, 4052)),
        ("hx8k", "ct256") => ("icestorm-20250207-xumi-2", 1652480, (908, 4052)),
        ("up5k", "sg48") => ("icestorm-20250207-xumi-2", 1219104, (936, 4234)),
        ("ccgm1a1", "fbga324") => (
            "peppercorn-1.15-worst_spd-composite-1",
            7003384,
            (562, 1589),
        ),
        target => panic!("not one of the four registered packages: {target:?}"),
    };
    assert_eq!(device.revision, revision);
    assert_eq!(index.len(), edges);
    for relative in [false, true] {
        let table = Table::build(&graph, index.len(), relative);
        table.verify(&graph);
        if relative {
            assert_eq!((table.flags.len(), table.values.len()), expected);
        }
    }
    for round in 0..8 {
        let mut reference = None;
        for relative in [round % 2 != 0, round % 2 == 0] {
            let start = Instant::now();
            let table = Table::build(&graph, index.len(), relative);
            let built = Instant::now();
            let forward = table.scan(&bits, None);
            let scanned = Instant::now();
            let reverse = table.scan(&bits, Some(&index));
            let done = Instant::now();
            assert_eq!(forward, reverse);
            assert_eq!(*reference.get_or_insert(forward), forward);
            println!(
                "{}",
                json!({
                    "part":device.part, "package":device.package, "revision":device.revision,
                    "round":round, "relative":relative, "enabled":forward,
                    "edges":index.len(), "entries":table.flags.len(), "writes":table.values.len(),
                    "bytes":table.bytes(), "build_ns":(built-start).as_nanos(),
                    "forward_ns":(scanned-built).as_nanos(), "incoming_ns":(done-scanned).as_nanos(),
                })
            );
        }
    }
}
