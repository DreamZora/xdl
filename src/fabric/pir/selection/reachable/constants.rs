//! A logical literal can feed several physically disconnected islands.
//! Intersect the possible source wires within a group; only split when
//! no source can serve the whole group. Placement still selects each site.
use super::{same_cover, Access, Cell, Circuit, PinMap, Wire};
use std::collections::BTreeSet;

struct Group<'a> {
    sources: BTreeSet<Wire>,
    loads: Vec<(usize, &'a str)>,
}

fn groups<'a>(
    access: &mut Access<'_>,
    circuit: &'a Circuit,
    pins: &PinMap,
    driver: &Cell,
) -> Option<Vec<Group<'a>>> {
    let net = driver.outputs["O"];
    let sites = access
        .starts
        .get(driver.kind.as_str())?
        .get(&driver.params.len())?;
    access.remaining = access.remaining.checked_sub(sites.len())?;
    let roots: BTreeSet<_> = sites.iter().map(|s| s.pins["O"]).collect();
    if roots.len() < 2 {
        return None;
    }
    let mut groups: Vec<Group<'_>> = Vec::new();
    let mut paths = Vec::new();
    for root in roots {
        paths.push((root, access.walk(vec![root])?));
    }
    for (index, cell) in circuit.cells.iter().enumerate() {
        for (pin, &input) in &cell.inputs {
            if input != net {
                continue;
            }
            let sinks = access
                .starts
                .get(cell.kind.as_str())?
                .get(&cell.params.len())?;
            access.remaining = access
                .remaining
                .checked_sub(paths.len().checked_mul(sinks.len())?)?;
            let mut sources = BTreeSet::new();
            for (root, reachable) in &paths {
                if sinks.iter().any(|site| {
                    site.pad.as_ref() == pins.get(&cell.name)
                        && site
                            .pins
                            .get(pin)
                            .is_some_and(|&w| reachable.contains(&(w, false)))
                }) {
                    sources.insert(*root);
                }
            }
            if sources.is_empty() {
                return None;
            }
            let load = (index, pin.as_str());
            if let Some(group) = groups.iter_mut().find(|g| !g.sources.is_disjoint(&sources)) {
                group.sources.retain(|w| sources.contains(w));
                group.loads.push(load);
            } else {
                groups.push(Group {
                    sources,
                    loads: vec![load],
                });
            }
        }
    }
    (groups.len() > 1).then_some(groups)
}

pub(super) fn extend(access: &mut Access<'_>, covers: &mut Vec<(String, Circuit)>, pins: &PinMap) {
    let mut storage = 1usize << 22;
    for index in 0..covers.len() {
        let (name, circuit) = &covers[index];
        let mut drivers = circuit
            .cells
            .iter()
            .filter(|c| c.inputs.is_empty() && matches!(c.kind.as_str(), "truth:0" | "truth:1"))
            .peekable();
        if drivers.peek().is_none() {
            continue;
        }
        let mut updated = None;
        let mut fresh = circuit
            .cells
            .iter()
            .flat_map(|c| c.outputs.values())
            .max()
            .copied()
            .unwrap_or(0);
        let mut cost: usize = circuit.cells.iter().map(|c| c.params.len() + 1).sum();
        for driver in drivers {
            let Some(groups) = groups(access, circuit, pins, driver) else {
                continue;
            };
            cost += groups.len() - 1;
            if cost > storage {
                return;
            }
            let next = updated.get_or_insert_with(|| circuit.clone());
            for group in groups.into_iter().skip(1) {
                fresh += 1;
                let mut copy = driver.clone();
                copy.name = format!("{}$constant{fresh}", driver.name);
                copy.outputs.insert("O".into(), fresh);
                for (cell, pin) in group.loads {
                    *next.cells[cell].inputs.get_mut(pin).unwrap() = fresh;
                }
                next.cells.push(copy);
            }
        }
        if let Some(next) = updated {
            if !covers.iter().any(|(_, c)| same_cover(c, &next)) {
                storage -= cost;
                covers.push((format!("{name}-reachable-constants"), next));
            }
        }
    }
}
