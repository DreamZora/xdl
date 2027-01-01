//! Reconstruct the driven trees from the proposed placement and routes.
//! A path search is not proof that the final switches implement those paths.
use super::{Cell, Circuit, Device, Graph, Layout, Net, PinMap, Site, Wire, Write};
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

struct Configuration {
    bits: Vec<u8>,
    assigned: Vec<bool>,
}

impl Configuration {
    fn set(&mut self, writes: &[Write]) -> Result<(), String> {
        for &write in writes {
            let addr = (write >> 1) as usize;
            let value = (write & 1) as u8;
            if self.assigned[addr] && self.bits[addr] != value {
                return Err(format!("conflicting configuration writes at bit {addr}"));
            }
            self.bits[addr] = value;
            self.assigned[addr] = true;
        }
        Ok(())
    }

    fn enabled(&self, writes: &[Write]) -> bool {
        writes
            .iter()
            .all(|&w| self.bits[(w >> 1) as usize] == (w & 1) as u8)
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
        config: &mut Configuration,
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
        let mut config = Configuration {
            bits: vec![0; self.bits as usize],
            assigned: vec![false; self.bits as usize],
        };
        for &addr in &self.ones {
            config.bits[addr as usize] = 1;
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
        // A default selector, shared field or enabled pass gate can connect
        // another driver to a used wire even if the route omitted that arc.
        for (from, edges) in graph.edges.iter().enumerate() {
            for &edge in edges {
                if let Some(&(net, negative)) = owner.get(&edge.to) {
                    if config.enabled(graph.settings(edge))
                        && owner.get(&(from as Wire)) != Some(&(net, negative ^ edge.invert))
                    {
                        return Err(format!(
                            "net {net}: unintended switch {from} -> {}",
                            edge.to
                        ));
                    }
                }
            }
        }
        Ok(config.bits)
    }
}
