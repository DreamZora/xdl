use super::{Circuit, Device, Graph, Layout, Net, Wire};
use serde::Serialize;
use std::collections::{BTreeMap, HashMap};

#[derive(Serialize)]
pub(super) struct Route<'a> {
    pub net: Net,
    pub from: usize,
    pub from_pin: &'a str,
    pub to: usize,
    pub to_pin: &'a str,
    pub wire: Wire,
    pub delay_ps: Option<i64>,
    pub switches: usize,
    pub missing: Vec<(Wire, usize)>,
}

pub(super) struct Wiring<'a> {
    pub routes: Vec<Route<'a>>,
    pub clocks: BTreeMap<Net, &'a str>,
    pub sinks: Vec<BTreeMap<&'a str, usize>>,
}

impl<'a> Wiring<'a> {
    pub fn read(
        device: &Device,
        graph: &Graph,
        circuit: &'a Circuit,
        layout: &Layout,
    ) -> Result<Self, String> {
        let mut clocks = BTreeMap::new();
        let mut drivers = BTreeMap::new();
        let mut previous = HashMap::new();
        let mut routes = Vec::new();
        let mut sinks = vec![BTreeMap::new(); circuit.cells.len()];
        let wire_at = |index: usize, pin: &str| {
            layout
                .sites
                .get(index)
                .and_then(|id| device.sites.get(*id))
                .and_then(|site| site.pins.get(pin))
                .copied()
                .ok_or_else(|| format!("missing placed pin {index}.{pin}"))
        };
        for (index, cell) in circuit.cells.iter().enumerate() {
            for (pin, &net) in &cell.outputs {
                drivers.insert(net, (index, pin.as_str(), wire_at(index, pin)?));
                if cell.kind == "clock" {
                    clocks.insert(net, cell.name.as_str());
                }
            }
        }
        // Work backwards from each load, never add parallel fanout branches.
        // The physical legality checks already ran in configure().
        for (&net, hops) in &layout.routes {
            for &(from, id) in hops {
                let edge = graph
                    .edges
                    .get(from as usize)
                    .and_then(|list| list.get(id))
                    .ok_or_else(|| format!("net {net}: missing switch {from}:{id}"))?;
                previous.insert((net, edge.to), (from, id, edge.delay_ps));
            }
        }
        for (index, cell) in circuit.cells.iter().enumerate() {
            for (pin, &net) in &cell.inputs {
                let &(from, from_pin, driver) = drivers
                    .get(&net)
                    .ok_or_else(|| format!("net {net}: missing driver"))?;
                let wire = wire_at(index, pin)?;
                let mut cursor = wire;
                let mut switches = 0;
                let mut missing = Vec::new();
                let mut delay = 0i64;
                while cursor != driver {
                    let &(parent, id, ps) = previous.get(&(net, cursor)).ok_or_else(|| {
                        format!("net {net}: missing timing route to {index}.{pin}")
                    })?;
                    switches += 1;
                    if switches > previous.len() {
                        return Err(format!("net {net}: cyclic route"));
                    }
                    if ps == 0 {
                        missing.push((parent, id));
                    }
                    delay += i64::from(ps);
                    cursor = parent;
                }
                missing.reverse();
                sinks[index].insert(pin.as_str(), routes.len());
                routes.push(Route {
                    net,
                    from,
                    from_pin,
                    to: index,
                    to_pin: pin,
                    wire,
                    delay_ps: missing.is_empty().then_some(delay),
                    switches,
                    missing,
                });
            }
        }
        Ok(Self {
            routes,
            clocks,
            sinks,
        })
    }
}
