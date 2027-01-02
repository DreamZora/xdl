//! Rebind pairs of tables to shared physical inputs. Co-location, names and
//! the count of outputs do not imply sharing: actual conductors do. This is
//! only candidate generation; the router still checks all sites, exits,
//! configuration writes and timing, including those outside this pair.
use crate::fabric::{Cell, Circuit, Device, Net, PinMap, Site, Wire};
use std::collections::{btree_map::Entry, BTreeMap, BTreeSet};

type Inputs = BTreeMap<String, Net>;

struct Port<'a> {
    cell: &'a Cell,
    wires: Vec<Wire>,
    nets: BTreeSet<Net>,
}

impl<'a> Port<'a> {
    fn new(cell: &'a Cell, site: &Site) -> Option<Self> {
        let wires = (0..site.params.len().ilog2())
            .map(|i| site.pins.get(&format!("I{i}")).copied())
            .collect::<Option<_>>()?;
        Some(Self {
            cell,
            wires,
            nets: cell.inputs.values().copied().collect(),
        })
    }

    fn rebind(&self, assignments: &BTreeMap<Wire, Net>) -> Option<Inputs> {
        let mut pins = Inputs::new();
        let mut needed = self.nets.clone();
        for (i, wire) in self.wires.iter().enumerate() {
            if let Some(&net) = assignments.get(wire) {
                if needed.remove(&net) {
                    pins.insert(format!("I{i}"), net);
                }
            }
        }
        needed.is_empty().then_some(pins)
    }

    fn align(&self, other: &Self, anchors: &BTreeMap<Wire, Net>) -> Option<(Inputs, Inputs)> {
        let common: Vec<_> = self
            .wires
            .iter()
            .filter(|w| other.wires.contains(w))
            .collect();
        if common.is_empty() {
            return None;
        }
        // Start with pads driving these wires directly. A shared terminal
        // cannot carry two nets even when their current values are equal.
        let mut assigned = BTreeMap::new();
        let mut left = self.nets.clone();
        let mut right = other.nets.clone();
        for wire in self.wires.iter().chain(&other.wires) {
            if let Some(&net) = anchors.get(wire) {
                assigned.insert(*wire, net);
                if self.wires.contains(wire) {
                    left.remove(&net);
                }
                if other.wires.contains(wire) {
                    right.remove(&net);
                }
            }
        }
        let mut shared = left
            .intersection(&right)
            .copied()
            .collect::<Vec<_>>()
            .into_iter();
        for &wire in &common {
            if let Entry::Vacant(entry) = assigned.entry(*wire) {
                if let Some(net) = shared.next() {
                    entry.insert(net);
                    left.remove(&net);
                    right.remove(&net);
                }
            }
        }
        // Fill private terminals before using any remaining shared pin
        // with the corresponding pin of the other table left idle.
        for (port, mut rest) in [(self, left), (other, right)] {
            for wire in port
                .wires
                .iter()
                .filter(|w| !common.contains(w))
                .chain(common.iter().copied())
            {
                if let Entry::Vacant(entry) = assigned.entry(*wire) {
                    if let Some(net) = rest.pop_first() {
                        entry.insert(net);
                    }
                }
            }
        }
        let a = self.rebind(&assigned)?;
        let b = other.rebind(&assigned)?;
        (a != self.cell.inputs || b != other.cell.inputs).then_some((a, b))
    }
}

// Source address of each row after rewiring. Unconnected old pins have
// identical halves by construction and can be read as zero.
pub(super) fn apply(cell: &mut Cell, mut inputs: Inputs) {
    // A sampled table has the same address semantics as a combinational
    // table. Its clock is not an address axis.
    let clock = cell.inputs.remove_entry("CLK");
    let mask = |pin: &str| 1usize << pin[1..].parse::<usize>().unwrap();
    let new: BTreeMap<_, _> = inputs.iter().map(|(pin, &net)| (net, mask(pin))).collect();
    let bits: Vec<_> = cell
        .inputs
        .iter()
        .map(|(pin, net)| (new[net], mask(pin)))
        .collect();
    cell.params = (0..cell.params.len())
        .map(|address| {
            let source = bits.iter().fold(
                0,
                |row, &(to, from)| {
                    if address & to == 0 {
                        row
                    } else {
                        row | from
                    }
                },
            );
            cell.params[source]
        })
        .collect();
    inputs.extend(clock);
    cell.inputs = inputs;
}

pub(super) fn extend(
    covers: &mut Vec<(String, Circuit)>,
    device: &Device,
    pins: &PinMap,
    conflicts: &mut Vec<String>,
) {
    if device.schema != 2
        || !covers.iter().any(|(_, c)| {
            c.cells
                .iter()
                .filter(|cell| cell.kind == "lut")
                .nth(1)
                .is_some()
        })
    {
        return;
    }
    let pads: BTreeMap<_, _> = device
        .sites
        .iter()
        .filter(|s| s.kind == "input")
        .filter_map(|s| Some((s.pad.as_ref()?, *s.pins.get("O")?)))
        .collect();
    let mut tables = BTreeMap::<usize, Vec<&Site>>::new();
    for site in &device.sites {
        if site.kind == "lut" {
            tables.entry(site.params.len()).or_default().push(site);
        }
    }
    let slots: usize = tables.values().map(Vec::len).sum();
    let first = covers.len();
    let mut trials = 16_384usize;
    let mut storage = 1usize << 22;
    for n in 0..first {
        let (label, circuit) = &covers[n];
        let logical: Vec<_> = circuit
            .cells
            .iter()
            .enumerate()
            .filter(|(_, c)| c.kind == "lut")
            .collect();
        let cost = circuit
            .cells
            .iter()
            .map(|c| 1 + c.params.len())
            .sum::<usize>();
        if logical.len() < 2 || logical.len() > slots || cost > storage {
            continue;
        }
        let anchors = circuit
            .cells
            .iter()
            .filter(|c| c.kind == "input")
            .filter_map(|c| Some((*pads.get(pins.get(&c.name)?)?, c.outputs["O"])))
            .collect();
        let mut variants = BTreeSet::new();
        'pairs: for (pos, &(i, a)) in logical.iter().enumerate() {
            for &(j, b) in &logical[pos + 1..] {
                for &sa in &tables[&a.params.len()] {
                    for &sb in &tables[&b.params.len()] {
                        if trials == 0
                            || storage < cost
                            || covers.len() + variants.len() == first + 8
                        {
                            break 'pairs;
                        }
                        trials -= 1;
                        if std::ptr::eq(sa, sb) {
                            continue;
                        }
                        let (Some(left), Some(right)) = (Port::new(a, sa), Port::new(b, sb)) else {
                            continue;
                        };
                        let required = left.nets.union(&right.nets).count();
                        let available = left
                            .wires
                            .iter()
                            .chain(&right.wires)
                            .collect::<BTreeSet<_>>()
                            .len();
                        if required > available {
                            if conflicts.len() < 4 {
                                conflicts.push(format!(
                                    "{label}: {} + {} need {required} distinct signals; {} + {} have {available} input wires",
                                    a.name, b.name, sa.name, sb.name
                                ));
                            }
                            continue;
                        }
                        let Some((x, y)) = left.align(&right, &anchors) else {
                            continue;
                        };
                        if variants.insert((i, j, x, y)) {
                            storage -= cost;
                        }
                    }
                }
            }
        }
        let additions: Vec<_> = variants
            .into_iter()
            .enumerate()
            .map(|(k, (i, j, x, y))| {
                let mut paired = circuit.clone();
                apply(&mut paired.cells[i], x);
                apply(&mut paired.cells[j], y);
                (format!("{label}-paired-{k}"), paired)
            })
            .collect();
        covers.extend(additions);
        if trials == 0 || covers.len() == first + 8 {
            break;
        }
    }
}
