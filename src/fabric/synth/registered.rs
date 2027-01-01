//! A registered table exposes Q but no combinational tap. Folding is legal
//! only if the table's sole consumer is the D pin of that register.
use super::lut::repack;
use super::{Circuit, Device};
use std::collections::BTreeMap;

pub(super) fn variants(
    covers: &mut Vec<(String, Circuit)>,
    device: &Device,
    remaining: &mut usize,
    limit: usize,
) {
    let mut supply = BTreeMap::new();
    for site in &device.sites {
        if site.kind == "registered_table" && site.params.len().is_power_of_two() {
            *supply.entry(site.params.len()).or_insert(0usize) += 1;
        }
    }
    if supply.is_empty() {
        return;
    }
    let mut packed = Vec::new();
    for (key, circuit) in covers.iter().take(limit - covers.len()) {
        if let Some(next) = fold(circuit, supply.clone(), remaining) {
            packed.push((format!("{key}-registered"), next));
        }
    }
    // Leave each separate solution available: a shared clock, an occupied
    // site, or an inaccessible pin can still invalidate a packed choice.
    covers.splice(..0, packed);
}

fn fold(
    circuit: &Circuit,
    mut supply: BTreeMap<usize, usize>,
    remaining: &mut usize,
) -> Option<Circuit> {
    let cells = &circuit.cells;
    let nets = cells.iter().map(|c| c.outputs.len()).sum();
    let mut users = vec![0usize; nets];
    let mut drivers = vec![None; nets];
    for (index, cell) in cells.iter().enumerate() {
        for &net in cell.inputs.values() {
            users[net] += 1;
        }
        if cell.kind == "lut" {
            drivers[cell.outputs["O"]] = Some(index);
        }
    }

    let mut omit = vec![false; cells.len()];
    let mut replacements = vec![None; cells.len()];
    let mut rows = cells.iter().map(|c| c.params.len()).sum::<usize>();
    for (index, cell) in cells.iter().enumerate() {
        if cell.kind != "dff" {
            continue;
        }
        let d = cell.inputs["D"];
        let Some(driver) = drivers[d].filter(|_| users[d] == 1) else {
            continue;
        };
        // Before pin permutations, active address bits are contiguous and
        // the unused high bits repeat the same function. Match on support,
        // not the padding width of the original unregistered site.
        let table = &cells[driver];
        let active = 1usize << table.inputs.len();
        if let Some((&size, count)) = supply.range_mut(active..).find(|(_, n)| **n != 0) {
            *count -= 1;
            rows = (rows - table.params.len()).checked_add(size)?;
            omit[driver] = true;
            replacements[index] = Some((driver, size));
        }
    }
    if !omit.contains(&true) {
        return None;
    }
    *remaining = remaining.checked_sub(rows)?;
    let mut result = Vec::new();
    for (index, cell) in cells.iter().enumerate() {
        if omit[index] {
            continue;
        }
        let mut next = cell.clone();
        if let Some((driver, size)) = replacements[index] {
            let table = &cells[driver];
            next.kind = "registered_table".into();
            next.inputs.remove("D");
            next.inputs.extend(table.inputs.clone());
            let active = 1usize << table.inputs.len();
            next.params = table.params[..active].repeat(size / active);
        }
        result.push(next);
    }
    Some(repack(result, nets))
}
