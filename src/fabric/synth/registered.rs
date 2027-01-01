//! Match a register's *input cut* to a sampled table before covering any
//! remaining combinational logic. Neither a separate LUT nor a standalone
//! register is necessary. A sampled table exposes Q only, never a data tap.
use super::lut::Cut;
use super::{bus, Cell, Net};
use std::collections::BTreeMap;

#[derive(Default)]
pub(super) struct Inventory {
    tables: BTreeMap<usize, usize>,
    pub standalone: usize,
}

impl Inventory {
    pub fn add(&mut self, rows: usize) {
        *self.tables.entry(rows).or_default() += 1;
    }

    pub fn sampled<'a>(
        &self,
        cells: &[Cell],
        remaining: &mut usize,
        // Return an eligible input cut and whether the ordinary combinational
        // driver exists. Its input cones must have real, independent drivers.
        lookup: impl Fn(Net, usize) -> (Option<&'a Cut>, bool),
    ) -> Result<Option<Vec<Cell>>, String> {
        if self.tables.is_empty() {
            return Ok(None);
        }
        let mut registers = Vec::new();
        let mut users = BTreeMap::new();
        for (i, cell) in cells.iter().enumerate() {
            for &net in cell.inputs.values() {
                *users.entry(net).or_insert(0usize) += 1;
            }
            if cell.kind == "dff" {
                registers.push(i);
            }
        }
        let mut supply = self.tables.clone();
        let mut packed = None;
        let mut budget = *remaining;
        // Reserve sampled tables for otherwise impossible captures before
        // folding optional equations. Keep shared combinational taps live.
        let mut candidates = Vec::new();
        for &i in &registers {
            let d = cells[i].inputs["D"];
            let (cut, driver) = lookup(d, *self.tables.last_key_value().unwrap().0);
            let required = self.standalone == 0 || !driver;
            if !required && (users[&d] > 1 || cut.is_none()) && self.standalone >= registers.len() {
                continue;
            }
            let width = cut.map_or(2, |c| c.table.len());
            candidates.push((!required, std::cmp::Reverse(width), i, cut, driver));
        }
        candidates.sort_by_key(|&(optional, width, i, ..)| (optional, width, i));
        for (optional, _, i, cut, driver) in candidates {
            let d = cells[i].inputs["D"];
            if !driver && cut.is_none() {
                return Err(format!("{}: no registered input cut", cells[i].name));
            }
            let mut cut = cut;
            let active = cut.map_or(2, |c| c.table.len());
            let size = supply.range(active..).next().map(|(&n, _)| n).or_else(|| {
                if optional || !driver {
                    return None;
                }
                // A separately realizable function can feed an identity
                // sampled table when only a narrower site remains.
                cut = None;
                supply.range(2..).next().map(|(&n, _)| n)
            });
            let Some(size) = size else {
                if optional {
                    continue;
                }
                return Err(format!(
                    "{}: no available registered table for {active} rows",
                    cells[i].name
                ));
            };
            let count = supply.get_mut(&size).unwrap();
            *count -= 1;
            if *count == 0 {
                supply.remove(&size);
            }
            budget = budget
                .checked_sub(size)
                .ok_or("registered table row budget exceeded")?;
            let cell = &mut packed.get_or_insert_with(|| cells.to_vec())[i];
            cell.kind = "registered_table".into();
            cell.inputs.remove("D");
            let (pins, truth): (&[Net], &[u8]) = match cut {
                Some(cut) => (&cut.pins, &cut.table),
                None => (std::slice::from_ref(&d), &[0, 1]),
            };
            cell.inputs.extend(bus("I", pins));
            cell.params = truth.repeat(size / truth.len());
        }
        *remaining = budget;
        Ok(packed)
    }
}
