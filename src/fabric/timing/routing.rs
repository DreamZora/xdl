use super::composite::{Index, Owner};
use super::{Circuit, Device, Graph, Layout, Net, Wire};
use serde::Serialize;
use std::collections::{BTreeMap, HashMap};

type Hop = (Wire, usize);

#[derive(Clone, Copy)]
struct Step {
    hop: Hop,
    ps: u32,
    owner: Owner,
}

// The neighboring timing arc must occur in this very path, not just on
// another branch of the tree. Reject chains and ambiguous sharing.
fn charged_to(steps: &[Step], index: usize) -> Option<Hop> {
    let adjacent = match steps[index].owner {
        Owner::Independent => return None,
        Owner::Previous => {
            let before = index.checked_sub(1)?;
            if before > 0 && steps[before - 1].owner == Owner::Next {
                return None;
            }
            before
        }
        Owner::Next => {
            if steps
                .get(index + 2)
                .is_some_and(|s| s.owner == Owner::Previous)
            {
                return None;
            }
            index + 1
        }
    };
    steps.get(adjacent).filter(|s| s.ps != 0).map(|s| s.hop)
}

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
    pub missing: Vec<Hop>,
    pub covered: Vec<(Hop, Hop)>,
}

pub(super) struct Wiring<'a> {
    pub routes: Vec<Route<'a>>,
    /// Only requested when binding per-corner switch tables.
    pub paths: Vec<Vec<Hop>>,
    pub clocks: BTreeMap<Net, &'a str>,
    pub sinks: Vec<BTreeMap<&'a str, usize>>,
}

impl<'a> Wiring<'a> {
    pub fn read(
        device: &Device,
        graph: &Graph,
        circuit: &'a Circuit,
        layout: &Layout,
        keep_hops: bool,
    ) -> Result<Self, String> {
        let index = Index::read(graph, &device.timing.composite)?;
        let mut clocks = BTreeMap::new();
        let mut drivers = BTreeMap::new();
        let mut previous = HashMap::new();
        let mut routes = Vec::new();
        let mut paths = Vec::new();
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
                previous.insert(
                    (net, edge.to),
                    Step {
                        hop: (from, id),
                        ps: edge.delay_ps,
                        owner: index.get(from, id),
                    },
                );
            }
        }
        let mut steps = Vec::new();
        for (index, cell) in circuit.cells.iter().enumerate() {
            for (pin, &net) in &cell.inputs {
                let &(from, from_pin, driver) = drivers
                    .get(&net)
                    .ok_or_else(|| format!("net {net}: missing driver"))?;
                let wire = wire_at(index, pin)?;
                let mut cursor = wire;
                steps.clear();
                while cursor != driver {
                    let &step = previous.get(&(net, cursor)).ok_or_else(|| {
                        format!("net {net}: missing timing route to {index}.{pin}")
                    })?;
                    steps.push(step);
                    if steps.len() > previous.len() {
                        return Err(format!("net {net}: cyclic route"));
                    }
                    cursor = step.hop.0;
                }
                steps.reverse();
                let mut delay = 0i64;
                let mut covered = Vec::new();
                let mut missing = Vec::new();
                for (n, step) in steps.iter().enumerate() {
                    if step.ps > 0 {
                        delay += i64::from(step.ps);
                    } else if let Some(owner) = charged_to(&steps, n) {
                        covered.push((step.hop, owner));
                    } else {
                        missing.push(step.hop);
                    }
                }
                sinks[index].insert(pin.as_str(), routes.len());
                if keep_hops {
                    paths.push(steps.iter().map(|s| s.hop).collect());
                }
                routes.push(Route {
                    net,
                    from,
                    from_pin,
                    to: index,
                    to_pin: pin,
                    wire,
                    delay_ps: missing.is_empty().then_some(delay),
                    switches: steps.len(),
                    missing,
                    covered,
                });
            }
        }
        Ok(Self {
            routes,
            paths,
            clocks,
            sinks,
        })
    }
}
