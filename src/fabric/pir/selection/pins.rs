//! Estimate arrivals along table dependencies before placement. This only
//! proposes a cover: real paths, shared wires and constraints are checked
//! after routing by the same code as every other cover.
use super::fracture;
use crate::fabric::{Circuit, Net};
use serde_json::Value;
use std::cmp::Reverse;
use std::collections::BTreeMap;

struct PinOrder {
    late: Vec<u64>,
    fastest: Vec<usize>,
}

// The same logical table may fit multiple physical modes. Before placement
// take the envelope over modes with complete per-pin measurements. A missing
// arc never becomes a zero delay or a reason to prefer that input.
fn orders(bindings: &Value) -> BTreeMap<usize, PinOrder> {
    let mut result = BTreeMap::new();
    let Some(corners) = bindings["scenarios"]["corners"].as_object() else {
        return result;
    };
    let mut envelopes = BTreeMap::<usize, Vec<u64>>::new();
    for (name, mode) in bindings["modes"].as_object().into_iter().flatten() {
        if mode["kind"] != "lut" {
            continue;
        }
        let ports = &mode["ports"];
        let inputs = ports.as_object().unwrap().len() - 1;
        let output = ports["O"].as_str().unwrap();
        let arc = |i: usize| {
            let pin = ports[format!("I{i}")].as_str()?;
            corners.values().try_fold(0u64, |worst, corner| {
                // Single-bound objects cannot participate in pin ordering.
                let pair = &corner["cells"][name]["comb"][pin][output];
                let [_, late] = pair.as_array()?.as_slice() else {
                    return None;
                };
                Some(worst.max(late.as_u64()?))
            })
        };
        let Some(delays) = (0..inputs).map(arc).collect::<Option<Vec<_>>>() else {
            continue;
        };
        let upper = envelopes
            .entry(1 << inputs)
            .or_insert_with(|| vec![0; inputs]);
        for (bound, delay) in upper.iter_mut().zip(delays) {
            *bound = (*bound).max(delay);
        }
    }
    for (rows, late) in envelopes {
        let mut fastest: Vec<_> = (0..late.len()).collect();
        fastest.sort_unstable_by_key(|&i| (late[i], i));
        result.insert(rows, PinOrder { late, fastest });
    }
    result
}

fn assign(circuit: &mut Circuit, orders: &BTreeMap<usize, PinOrder>) -> bool {
    // Direct covers emit tables in dependency order and repack live net IDs.
    // Each independent source or non-table boundary starts a new local cone.
    let nets = circuit.cells.iter().map(|cell| cell.outputs.len()).sum();
    let mut arrival = vec![0u64; nets];
    let mut changed = false;
    for cell in &mut circuit.cells {
        if cell.kind != "lut" || cell.inputs.is_empty() {
            continue;
        }
        let Some(order) = orders.get(&cell.params.len()) else {
            continue;
        };
        let mut sources: Vec<Net> = cell.inputs.values().copied().collect();
        sources.sort_unstable_by_key(|&net| (Reverse(arrival[net]), net));
        // Pairing later arrivals with faster arcs minimizes the maximum
        // local sum. Unused addresses go to the slowest remaining pins.
        let mut next = BTreeMap::new();
        let mut finish = 0;
        for (&pin, net) in order.fastest.iter().zip(sources) {
            finish = finish.max(arrival[net] + order.late[pin]);
            next.insert(format!("I{pin}"), net);
        }
        let prior = cell.inputs.iter().map(|(pin, &net)| {
            let id = pin[1..].parse::<usize>().unwrap();
            arrival[net] + order.late[id]
        });
        if finish < prior.max().unwrap() {
            fracture::apply(cell, next);
            changed = true;
        }
        arrival[cell.outputs["O"]] = finish;
    }
    changed
}

pub(super) fn same_cover(left: &Circuit, right: &Circuit) -> bool {
    left.cells.len() == right.cells.len()
        && left.cells.iter().zip(&right.cells).all(|(a, b)| {
            a.kind == b.kind
                && a.inputs == b.inputs
                && a.outputs == b.outputs
                && a.params == b.params
        })
}

pub(super) fn extend(covers: &mut Vec<(String, Circuit)>, bindings: &Value) {
    let orders = orders(bindings);
    if !orders
        .values()
        .any(|order| order.late.windows(2).any(|pair| pair[0] != pair[1]))
    {
        return;
    }
    // Bound additional cover storage, not the arity of a legal table.
    let mut remaining = 1usize << 22;
    for i in 0..covers.len() {
        let (label, source) = &covers[i];
        let cost = source
            .cells
            .iter()
            .map(|c| c.params.len() + 1)
            .sum::<usize>();
        if cost > remaining {
            continue;
        }
        let mut variant = source.clone();
        if assign(&mut variant, &orders) && !covers.iter().any(|(_, c)| same_cover(c, &variant)) {
            remaining -= cost;
            covers.push((format!("{label}-arrival"), variant));
        }
    }
}
