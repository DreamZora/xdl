//! Reconstruct the driven trees from the proposed placement and routes.
//! A path search is not proof that the final switches implement those paths.
use super::{
    pnr::Incoming, Cell, Circuit, Device, Edge, Graph, Layout, Net, PinMap, Site, Wire, Write,
};
use std::collections::{BTreeMap, HashMap, HashSet};

pub fn site_writes(cell: &Cell, site: &Site) -> Result<Vec<Write>, String> {
    if cell.kind != site.kind || cell.params.len() != site.params.len() {
        return Err(format!("{}: incompatible site {}", cell.name, site.name));
    }
    let mut settings = site.writes.clone();
    for (&bit, fields) in cell.params.iter().zip(&site.params) {
        if bit > 1 || fields.is_empty() {
            return Err(format!("{}: invalid configuration field", cell.name));
        }
        settings.extend(fields.iter().map(|&value| value ^ u32::from(bit == 0)));
    }
    Ok(settings)
}

// The public byte-per-bit view and the packed production path share the
// exact same driver, conflict, topology and default-switch checks.
pub(super) trait Values {
    fn zeroed(len: usize) -> Self;
    fn bit(&self, addr: usize) -> u8;
    fn put(&mut self, addr: usize, value: u8);
}

impl Values for Vec<u8> {
    fn zeroed(len: usize) -> Self {
        vec![0; len]
    }

    fn bit(&self, addr: usize) -> u8 {
        self[addr]
    }

    fn put(&mut self, addr: usize, value: u8) {
        self[addr] = value;
    }
}

#[derive(Debug)]
pub(super) struct Packed {
    bytes: Vec<u8>,
    len: usize,
}

impl Packed {
    pub(super) fn from_bytes(len: usize, bytes: Vec<u8>) -> Self {
        debug_assert_eq!(bytes.len(), len.div_ceil(8));
        Self { bytes, len }
    }

    pub(super) fn bytes(&self) -> &[u8] {
        &self.bytes
    }

    pub(super) fn len(&self) -> usize {
        self.len
    }
}

impl Values for Packed {
    fn zeroed(len: usize) -> Self {
        Self {
            bytes: vec![0; len.div_ceil(8)],
            len,
        }
    }

    fn bit(&self, addr: usize) -> u8 {
        (self.bytes[addr / 8] >> (addr % 8)) & 1
    }

    fn put(&mut self, addr: usize, value: u8) {
        let byte = &mut self.bytes[addr / 8];
        let shift = addr % 8;
        *byte = (*byte & !(1 << shift)) | (value << shift);
    }
}

struct Configuration<B> {
    bits: B,
    // An explicit zero conflicts with a later one, unlike an initial zero.
    assigned: Vec<u64>,
}

impl<B: Values> Configuration<B> {
    fn new(len: usize) -> Self {
        Self {
            bits: B::zeroed(len),
            assigned: vec![0; len.div_ceil(64)],
        }
    }

    fn set(&mut self, writes: &[Write]) -> Result<(), String> {
        for &write in writes {
            let addr = (write >> 1) as usize;
            let value = (write & 1) as u8;
            let word = &mut self.assigned[addr / 64];
            let mask = 1u64 << (addr % 64);
            if *word & mask != 0 && self.bits.bit(addr) != value {
                return Err(format!("conflicting configuration writes at bit {addr}"));
            }
            self.bits.put(addr, value);
            *word |= mask;
        }
        Ok(())
    }

    fn enabled(&self, writes: &[Write]) -> bool {
        writes
            .iter()
            .all(|&w| self.bits.bit((w >> 1) as usize) == (w & 1) as u8)
    }

    // A default selector, shared field or enabled pass gate can connect
    // another driver to a reached wire even when the route omitted that arc.
    fn check_switches(
        &self,
        graph: &Graph,
        incoming: Option<&Incoming<'_>>,
        owner: &HashMap<Wire, (Net, bool)>,
    ) -> Result<usize, String> {
        let mut first = None;
        let mut visited = 0;
        let mut inspect = |from: Wire, id: usize, edge: Edge, (net, negative): (Net, bool)| {
            if self.enabled(graph.settings(edge))
                && owner.get(&from) != Some(&(net, negative ^ edge.invert))
            {
                // Retain the source/ordinal priority of the full scan
                // regardless of owner map or reverse adjacency order.
                let fault = (from, id, net, edge.to);
                if first.is_none_or(|prior| fault < prior) {
                    first = Some(fault);
                }
                return true;
            }
            false
        };
        if let Some(index) = incoming {
            for (&(from, id), name) in &index.disabled {
                let edge = graph.edges[from as usize][id];
                if self.enabled(graph.settings(edge)) {
                    return Err(format!(
                        "disabled_switches: switch {name:?} is enabled in the final configuration"
                    ));
                }
            }
            for (&to, &target) in owner {
                for &(from, id) in index.at(to) {
                    visited += 1;
                    let edge = graph.edges[from as usize][id as usize];
                    inspect(from, id as usize, edge, target);
                }
            }
        } else {
            // A standalone check need not allocate an index or assume the
            // caller supplied outgoing rows for wires with no successors.
            'rows: for (from, row) in graph.edges.iter().enumerate() {
                for (id, &edge) in row.iter().enumerate() {
                    visited += 1;
                    if owner
                        .get(&edge.to)
                        .is_some_and(|&target| inspect(from as Wire, id, edge, target))
                    {
                        break 'rows;
                    }
                }
            }
        }
        if let Some((from, _, net, to)) = first {
            return Err(format!("net {net}: unintended switch {from} -> {to}"));
        }
        Ok(visited)
    }
}

#[derive(Default)]
struct Connections {
    drivers: BTreeMap<Net, Wire>,
    sinks: Vec<(Net, Wire)>,
}

impl Connections {
    fn place(
        circuit: &Circuit,
        device: &Device,
        pins: &PinMap,
        layout: &Layout,
        config: &mut Configuration<impl Values>,
    ) -> Result<Self, String> {
        if layout.sites.len() != circuit.cells.len() {
            return Err("incomplete placement".into());
        }
        let mut used = HashSet::new();
        let mut bound = HashSet::new();
        let mut result = Self::default();
        for (cell, &index) in circuit.cells.iter().zip(&layout.sites) {
            let site = device.sites.get(index).ok_or("invalid site index")?;
            if site.resources.iter().any(|id| !used.insert(id)) {
                return Err(format!("{}: resource already occupied", site.name));
            }
            if let Some(pad) = &site.pad {
                if pins.get(&cell.name) != Some(pad) || !bound.insert(pad) {
                    return Err(format!("{}: unexpected or repeated pad {pad}", cell.name));
                }
            } else if matches!(cell.kind.as_str(), "input" | "output" | "clock") {
                return Err(format!("{}: unbound port", cell.name));
            }
            // Unlike a LUT with don't-care addresses, a carry segment must
            // have every declared pin, including any unused final exit.
            if device.schema == 2
                && site.kind.starts_with("adder:")
                && (cell.inputs.len() + cell.outputs.len() != site.pins.len()
                    || cell.inputs.keys().any(|p| p.starts_with('Q'))
                    || cell.outputs.keys().any(|p| !p.starts_with('Q')))
            {
                return Err(format!("{}: incomplete or reversed adder pins", cell.name));
            }
            let wire = |pin: &str| {
                site.pins
                    .get(pin)
                    .copied()
                    .ok_or_else(|| format!("{}: missing pin {pin}", site.name))
            };
            for (pin, &net) in &cell.outputs {
                if result.drivers.insert(net, wire(pin)?).is_some() {
                    return Err(format!("multiple drivers for net {net}"));
                }
            }
            for (pin, &net) in &cell.inputs {
                result.sinks.push((net, wire(pin)?));
            }
            config.set(&site_writes(cell, site)?)?;
        }
        if bound.len() != pins.len() {
            return Err("pin constraint without a port".into());
        }
        Ok(result)
    }
}

impl Device {
    /// Recheck every reached wire and every receiving pin against the logical
    /// netlist. Switch order in a route does not affect the result.
    pub fn configure(
        &self,
        graph: &Graph,
        circuit: &Circuit,
        pins: &PinMap,
        layout: &Layout,
    ) -> Result<Vec<u8>, String> {
        self.configure_layout(graph, circuit, pins, layout, None)
    }

    /// Check all incoming arcs to independently reconstructed owners,
    /// reusing only the immutable device index from the search.
    pub fn configure_indexed(
        &self,
        graph: &Graph,
        circuit: &Circuit,
        pins: &PinMap,
        layout: &Layout,
        index: &Incoming<'_>,
    ) -> Result<Vec<u8>, String> {
        index.check_graph(graph)?;
        self.configure_layout(graph, circuit, pins, layout, Some(index))
    }

    pub(super) fn configure_packed(
        &self,
        graph: &Graph,
        circuit: &Circuit,
        pins: &PinMap,
        layout: &Layout,
        index: &Incoming<'_>,
    ) -> Result<Packed, String> {
        index.check_graph(graph)?;
        self.configure_layout(graph, circuit, pins, layout, Some(index))
    }

    fn configure_layout<B: Values>(
        &self,
        graph: &Graph,
        circuit: &Circuit,
        pins: &PinMap,
        layout: &Layout,
        index: Option<&Incoming<'_>>,
    ) -> Result<B, String> {
        let mut config = Configuration::<B>::new(self.bits as usize);
        for &addr in &self.ones {
            config.bits.put(addr as usize, 1);
        }
        let nets = Connections::place(circuit, self, pins, layout, &mut config)?;
        if !layout.routes.keys().eq(nets.drivers.keys()) {
            return Err("route set differs from driven nets".into());
        }
        let mut owner = HashMap::new();
        for (net, root) in nets.drivers {
            let mut tree = HashMap::<Wire, Vec<(Wire, bool)>>::new();
            let mut destinations = HashSet::new();
            for &(from, index) in &layout.routes[&net] {
                let edge = *graph
                    .edges
                    .get(from as usize)
                    .and_then(|list| list.get(index))
                    .ok_or_else(|| format!("net {net}: unknown switch at wire {from}"))?;
                if edge.to == root || !destinations.insert(edge.to) {
                    return Err(format!("net {net}: wire {} driven twice", edge.to));
                }
                config.set(graph.settings(edge))?;
                tree.entry(from).or_default().push((edge.to, edge.invert));
            }
            let mut todo = vec![(root, false)];
            while let Some((wire, negative)) = todo.pop() {
                if owner.insert(wire, (net, negative)).is_some() {
                    return Err(format!("net {net}: short at wire {wire}"));
                }
                if let Some(fanout) = tree.remove(&wire) {
                    todo.extend(fanout.into_iter().map(|(to, inv)| (to, negative ^ inv)));
                }
            }
            if !tree.is_empty() {
                return Err(format!("net {net}: disconnected switches"));
            }
        }
        for (net, wire) in nets.sinks {
            if owner.get(&wire) != Some(&(net, false)) {
                return Err(format!(
                    "net {net}: disconnected or inverted sink at wire {wire}"
                ));
            }
        }
        config.check_switches(graph, index, &owner)?;
        Ok(config.bits)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn packed_assignments_and_public_bits_observe_identical_writes() {
        for len in [1, 7, 8, 9, 63, 64, 65, 131] {
            let mut packed = Configuration::<Packed>::new(len);
            let mut public = Configuration::<Vec<u8>>::new(len);
            for index in 0..len {
                packed.bits.put(index, 1);
                public.bits.put(index, 1);
            }
            for i in (0..len as u32).rev() {
                let write = 2 * i + u32::from(i % 3 == 1);
                for writes in [&[write, write][..], &[write ^ 1][..]] {
                    assert_eq!(packed.set(writes), public.set(writes));
                    assert_eq!(packed.enabled(writes), public.enabled(writes));
                }
            }
            for (id, &expected) in public.bits.iter().enumerate() {
                assert_eq!(expected, u8::from(id % 3 == 1));
                assert_eq!(packed.bits.bit(id), expected);
            }
            if !len.is_multiple_of(8) {
                assert_eq!(packed.bits.bytes().last().unwrap() >> (len % 8), 0);
            }
        }
    }

    #[test]
    fn one_marker_per_address_including_the_partial_last_word() {
        for (len, bytes) in [(64, 8), (65, 16), (6_166_960, 770_872)] {
            let mut config = Configuration::<Packed>::new(len);
            assert_eq!(config.bits.bytes().len(), len.div_ceil(8));
            assert_eq!(std::mem::size_of_val(&config.assigned[..]), bytes);
            let first = ((len - 1) as u32) << 1;
            config.set(&[first, first, 1]).unwrap();
            assert!(config.set(&[first | 1]).is_err());
        }
    }

    #[test]
    fn inspect_only_the_incoming_rows_of_reached_wires() {
        let disabled = |to| Edge {
            to,
            start: 0,
            count: 1,
            delay_ps: 1,
            invert: false,
        };
        let graph = Graph {
            edges: vec![
                vec![disabled(1), disabled(1)],
                vec![],
                vec![disabled(1), disabled(0)],
                vec![disabled(0)],
                vec![disabled(5)],
                vec![],
            ],
            writes: vec![1],
        };
        let index = Incoming::new(&graph);
        let config = Configuration::<Packed>::new(1);
        let count =
            |owners: &HashMap<_, _>| config.check_switches(&graph, Some(&index), owners).unwrap();
        let mut owners = HashMap::from([(0, (7, false)), (1, (7, false))]);
        assert_eq!(config.check_switches(&graph, None, &owners).unwrap(), 6);
        assert_eq!(count(&owners), 5);
        owners.insert(5, (8, false));
        assert_eq!(count(&owners), 6);
        owners.clear();
        assert_eq!(count(&owners), 0);
    }
}
