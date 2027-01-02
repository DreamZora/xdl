//! Use the actual directed switch graph to assign logical inputs to the
//! accessible subset of a physical table. No path is reserved here.
mod constants;

use super::{fracture, pins::same_cover, Fabric};
use crate::fabric::{Cell, Circuit, Net, PinMap, Site, Wire, SAMPLED};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::rc::Rc;

type Inputs = BTreeMap<String, Net>;
type Reach = Rc<HashSet<(Wire, bool)>>;
type Modes<'a> = HashMap<&'a str, BTreeMap<usize, Vec<&'a Site>>>;

// When all useful tables are fed through sparse crossbars, an earlier net
// may need to give up its first choice. Try empty pins before disturbing a
// match, preserving logical order when the possibilities are symmetric.
fn assign(
    net: usize,
    options: &[Vec<usize>],
    owners: &mut [Option<usize>],
    visited: &mut [bool],
) -> bool {
    for &pin in &options[net] {
        if owners[pin].is_none() {
            owners[pin] = Some(net);
            return true;
        }
    }
    for &pin in &options[net] {
        if !std::mem::replace(&mut visited[pin], true)
            && assign(owners[pin].unwrap(), options, owners, visited)
        {
            owners[pin] = Some(net);
            return true;
        }
    }
    false
}

struct Access<'a> {
    fabric: &'a Fabric<'a>,
    // Sorted distinct wire sets are shared across instances of a driver
    // mode. Only reached polarities are retained, not a matrix per device.
    starts: Modes<'a>,
    visited: HashMap<Vec<Wire>, Reach>,
    remaining: usize,
}

impl<'a> Access<'a> {
    fn new(fabric: &'a Fabric<'_>) -> Self {
        let mut starts = Modes::new();
        for site in &fabric.device.sites {
            starts
                .entry(site.kind.as_str())
                .or_default()
                .entry(site.params.len())
                .or_default()
                .push(site);
        }
        Self {
            fabric,
            starts,
            visited: HashMap::new(),
            remaining: 1 << 20,
        }
    }

    fn walk(&mut self, roots: Vec<Wire>) -> Option<Reach> {
        if let Some(row) = self.visited.get(&roots) {
            return Some(Rc::clone(row));
        }
        let mut stack: Vec<_> = roots.iter().map(|&w| (w, false)).collect();
        let mut seen: HashSet<_> = stack.iter().copied().collect();
        while let Some((wire, phase)) = stack.pop() {
            let outgoing = self.fabric.graph.edges.get(wire as usize)?;
            self.remaining = self.remaining.checked_sub(1 + outgoing.len())?;
            for (i, edge) in outgoing.iter().enumerate() {
                if self.fabric.incoming.disabled.contains_key(&(wire, i)) {
                    continue;
                }
                let state = (edge.to, phase ^ edge.invert);
                if seen.insert(state) {
                    stack.push(state);
                }
            }
        }
        let row = Rc::new(seen);
        self.visited.insert(roots, Rc::clone(&row));
        Some(row)
    }

    fn terminals(&mut self, driver: &Cell, output: &str, pins: &PinMap) -> Option<Reach> {
        let sites = self
            .starts
            .get(driver.kind.as_str())?
            .get(&driver.params.len())?;
        self.remaining = self.remaining.checked_sub(sites.len())?;
        let pad = match driver.kind.as_str() {
            "input" | "clock" => Some(pins.get(&driver.name)?),
            _ => None,
        };
        let mut roots: Vec<_> = sites
            .iter()
            .filter(|site| site.pad.as_ref() == pad)
            .filter_map(|site| site.pins.get(output).copied())
            .collect();
        roots.sort_unstable();
        roots.dedup();
        if roots.is_empty() {
            return None;
        }
        self.walk(roots)
    }

    fn bind(
        &mut self,
        cell: &Cell,
        drivers: &BTreeMap<Net, (&Cell, &str)>,
        pins: &PinMap,
    ) -> Option<Inputs> {
        let arity = cell.params.len().ilog2() as usize;
        let active: Vec<_> = (0..arity)
            .filter_map(|pin| {
                let name = format!("I{pin}");
                Some((pin, *cell.inputs.get(&name)?))
            })
            .collect();
        if active.is_empty() {
            return None;
        }
        let starts = active
            .iter()
            .map(|(_, net)| {
                let &(driver, output) = drivers.get(net)?;
                self.terminals(driver, output, pins)
            })
            .collect::<Option<Vec<_>>>()?;
        // Each endpoint vector belongs to a single site. A match built
        // from the union of all tables' inputs need not fit any of them.
        let sites = self
            .starts
            .get(cell.kind.as_str())?
            .get(&cell.params.len())?;
        let mut possible = vec![Vec::new(); active.len()];
        let mut proposal = None;
        for site in sites {
            self.remaining = self.remaining.checked_sub(arity * active.len())?;
            let mut wires = BTreeSet::new();
            for row in &mut possible {
                row.clear();
            }
            for pin in 0..arity {
                let wire = *site.pins.get(&format!("I{pin}"))?;
                if !wires.insert(wire) {
                    continue;
                }
                for (net, source) in starts.iter().enumerate() {
                    if source.contains(&(wire, false)) {
                        possible[net].push(pin);
                    }
                }
            }
            if active
                .iter()
                .enumerate()
                .all(|(i, (pin, _))| possible[i].contains(pin))
            {
                return None;
            }
            if proposal.is_some() {
                continue;
            }
            let mut owners = vec![None; arity];
            if (0..active.len())
                .all(|net| assign(net, &possible, &mut owners, &mut vec![false; arity]))
            {
                proposal = Some(owners);
            }
        }
        let mut next = Inputs::new();
        for (pin, net) in proposal?.into_iter().enumerate() {
            if let Some(net) = net {
                next.insert(format!("I{pin}"), active[net].1);
            }
        }
        Some(next)
    }
}

pub(super) fn extend(
    covers: &mut Vec<(String, Circuit)>,
    fabric: &Fabric<'_>,
    pins: &PinMap,
) -> usize {
    if fabric.device.schema != 2 || fabric.declarations.is_none() {
        return covers.len();
    }
    let mut access = Access::new(fabric);
    let mut storage = 1usize << 22;
    for index in 0..covers.len() {
        let (name, circuit) = &covers[index];
        let cost: usize = circuit.cells.iter().map(|c| c.params.len() + 1).sum();
        if cost > storage || access.remaining == 0 {
            continue;
        }
        let drivers = circuit
            .cells
            .iter()
            .flat_map(|cell| {
                cell.outputs
                    .iter()
                    .map(move |(port, &net)| (net, (cell, port.as_str())))
            })
            .collect();
        let mut next = None;
        for (i, cell) in circuit.cells.iter().enumerate() {
            if cell.kind != "lut" && !SAMPLED.contains(&cell.kind.as_str()) {
                continue;
            }
            if let Some(inputs) = access.bind(cell, &drivers, pins) {
                let updated = &mut next.get_or_insert_with(|| circuit.clone()).cells[i];
                fracture::apply(updated, inputs);
            }
        }
        if let Some(updated) = next {
            if !covers.iter().any(|(_, c)| same_cover(c, &updated)) {
                storage -= cost;
                covers.push((format!("{name}-reachable"), updated));
            }
        }
    }
    let shared = covers.len();
    constants::extend(&mut access, covers, pins);
    shared
}
