//! Stable declarations are resolved against this graph, never against a past
//! layout. The independent checker walks energized switches from all drivers.
use super::{Circuit, Device, Graph, Hop, Layout, Signal, Value, Wire};
use crate::fabric::Cell;
use serde::Deserialize;
use std::collections::{BTreeMap, HashMap};

#[derive(Deserialize)]
pub(super) struct Demand {
    pub name: String,
    #[serde(default)]
    pub claims: BTreeMap<String, u64>,
    pub share: Option<String>,
}

impl Demand {
    pub fn site_signal(&self, cell: &Cell) -> Result<Option<Signal>, String> {
        if self.share.is_none() {
            return Ok(None);
        }
        let net = if cell.outputs.len() == 1 {
            cell.outputs.values().next()
        } else if cell.kind == "output" && cell.inputs.len() == 1 {
            cell.inputs.values().next()
        } else {
            None
        };
        net.map(|&net| Some((net, false)))
            .ok_or_else(|| format!("{}: shared site needs one signal", self.name))
    }
}

#[derive(Deserialize)]
struct Switch {
    from: Wire,
    index: usize,
    to: Wire,
    #[serde(flatten)]
    demand: Demand,
}

#[derive(Default)]
pub(super) struct Rules {
    pub pools: BTreeMap<String, u64>,
    pub sites: Vec<Demand>,
    pub switches: BTreeMap<Hop, Demand>,
}

impl Rules {
    pub fn read(device: &Device, graph: &Graph, data: &Value) -> Result<Self, String> {
        #[cfg(test)]
        super::tests::READS.set(super::tests::READS.get() + 1);
        if graph.edges.len() != device.wires as usize {
            return Err("routing graph and device wire counts differ".into());
        }
        if device.schema == 1 && data.is_null() {
            return Ok(Self::default()); // schema 1, no joint claims
        }
        let pools = BTreeMap::deserialize(&data["pools"]).map_err(|e| format!("pools: {e}"))?;
        let sites = Vec::<Demand>::deserialize(&data["sites"])
            .map_err(|e| format!("site bindings: {e}"))?;
        if sites.len() != device.sites.len()
            || sites
                .iter()
                .zip(&device.sites)
                .any(|(a, b)| a.name != b.name)
        {
            return Err("site bindings do not match this device".into());
        }
        let mut switches = BTreeMap::new();
        for entry in data["switches"]
            .as_array()
            .ok_or("missing switch bindings")?
        {
            let s = Switch::deserialize(entry).map_err(|e| format!("switch binding: {e}"))?;
            let edge = graph
                .edges
                .get(s.from as usize)
                .and_then(|row| row.get(s.index));
            if edge.is_none_or(|edge| edge.to != s.to)
                || switches.insert((s.from, s.index), s.demand).is_some()
            {
                return Err(format!(
                    "invalid or repeated switch binding {}:{}",
                    s.from, s.index
                ));
            }
        }
        if switches.len() != graph.edges.iter().map(Vec::len).sum::<usize>() {
            return Err("incomplete switch bindings".into());
        }
        let mut signatures = BTreeMap::new();
        for item in sites.iter().chain(switches.values()) {
            for (pool, &amount) in &item.claims {
                if !pools.contains_key(pool) || amount == 0 {
                    return Err(format!("{}: invalid claim on pool {pool}", item.name));
                }
            }
            if let Some(key) = &item.share {
                if key.is_empty()
                    || item.claims.is_empty()
                    || signatures
                        .insert(key, &item.claims)
                        .is_some_and(|first| first != &item.claims)
                {
                    return Err(format!(
                        "{}: inconsistent claims for share {key}",
                        item.name
                    ));
                }
            }
        }
        Ok(Self {
            pools,
            sites,
            switches,
        })
    }

    pub fn check(
        &self,
        circuit: &Circuit,
        device: &Device,
        graph: &Graph,
        layout: &Layout,
        bits: &[u8],
    ) -> Result<BTreeMap<String, u64>, String> {
        if bits.len() != device.bits as usize || layout.sites.len() != circuit.cells.len() {
            return Err("incomplete configuration or placement".into());
        }
        let mut used = self
            .pools
            .keys()
            .map(|key| (key.clone(), 0))
            .collect::<BTreeMap<_, u64>>();
        let mut shared = BTreeMap::new();
        let mut count = |item: &Demand, signal: Option<Signal>| -> Result<(), String> {
            if let Some(key) = &item.share {
                if let Some(prior) = shared.insert(key.clone(), signal) {
                    if prior != signal {
                        return Err(format!(
                            "{}: share {key} has incompatible drivers or polarity",
                            item.name
                        ));
                    }
                    return Ok(());
                }
            }
            for (pool, amount) in &item.claims {
                let total = used.get_mut(pool).unwrap();
                if *amount > self.pools[pool] - *total {
                    return Err(format!(
                        "{}: pool {pool} exceeds capacity {}",
                        item.name, self.pools[pool]
                    ));
                }
                *total += amount;
            }
            Ok(())
        };

        let mut todo = Vec::new();
        for (cell, &index) in circuit.cells.iter().zip(&layout.sites) {
            let site = device.sites.get(index).ok_or("invalid site index")?;
            if let Some(item) = self.sites.get(index) {
                count(item, item.site_signal(cell)?)?;
            }
            for (pin, &net) in &cell.outputs {
                let wire = *site.pins.get(pin).ok_or("missing driver pin")?;
                todo.push((wire, (net, false)));
            }
        }
        let mut owners = HashMap::new();
        while let Some((wire, signal)) = todo.pop() {
            if let Some(prior) = owners.insert(wire, signal) {
                if prior != signal {
                    return Err(format!("short or conflicting polarity at wire {wire}"));
                }
                if !self.switches.is_empty() {
                    // Timing and clock/control verification require a tree.
                    // A second energized path can have a different delay or
                    // consume a dedicated clock track despite equal polarity.
                    return Err(format!(
                        "multiple energized paths to wire {wire} on net {}",
                        signal.0
                    ));
                }
                continue;
            }
            // Include enabled but unrequested parallel arcs and default paths
            // leading away from the selected trees. Count a shared trunk once.
            for (index, &edge) in graph.edges[wire as usize].iter().enumerate() {
                if graph
                    .settings(edge)
                    .iter()
                    .all(|&w| bits[(w >> 1) as usize] == (w & 1) as u8)
                {
                    let next = (signal.0, signal.1 ^ edge.invert);
                    if let Some(item) = self.switches.get(&(wire, index)) {
                        count(item, Some(next))?;
                    }
                    todo.push((edge.to, next));
                }
            }
        }
        Ok(used)
    }
}
