//! A leaf exports one bit to the root. Normalize address order within each
//! table, never materializing the Cartesian product of all physical pins.
use super::logic::{rows, table_offsets, Budget, Field, Node};
use super::{check_name, names};
use std::collections::{BTreeMap, HashSet};

struct Table<'a> {
    name: &'a str,
    address: &'a [String],
    offsets: Vec<u32>,
}

impl<'a> Table<'a> {
    fn read(node: &'a Node, budget: &mut Budget) -> Result<Self, String> {
        let Node::Table {
            name,
            address,
            offsets,
            start,
        } = node
        else {
            return Err(format!("{}: table tree requires table nodes", node.name()));
        };
        if address.is_empty() {
            return Err(format!("{name}: empty table address"));
        }
        budget.charge(rows(address.len())?)?;
        let offsets = table_offsets(address, offsets.as_deref(), *start)
            .map_err(|e| format!("{name}: {e}"))?;
        Ok(Self {
            name,
            address,
            offsets,
        })
    }

    // The mapper emits truth in logical order; a table's address declaration
    // is the permutation required by its physical configuration memory.
    fn bind(&self, logical: &[&str], fields: &mut Vec<Field>) {
        let order: Vec<_> = self
            .address
            .iter()
            .map(|pin| {
                logical
                    .iter()
                    .position(|&p| p == pin)
                    .expect("validated address permutation")
            })
            .collect();
        for row in 0..self.offsets.len() {
            let physical = order.iter().rev().fold(0, |a, &i| 2 * a + (row >> i & 1));
            fields.push(Field {
                offset: self.offsets[physical],
                invert: false,
            });
        }
    }
}

pub(super) fn lower(
    inputs: &[String],
    output: &str,
    nodes: &[Node],
    result: &str,
    ports: &mut BTreeMap<String, String>,
    budget: &mut Budget,
    alias: &dyn Fn(u32) -> String,
) -> Result<(String, Vec<Field>), String> {
    let pins = names("tree input", inputs)?;
    let mut tables = BTreeMap::new();
    for node in nodes {
        let name = node.name();
        check_name("node", name)?;
        if name == output || pins.contains_key(name) || tables.contains_key(name) {
            return Err(format!("duplicate local name {name:?}"));
        }
        tables.insert(name, Table::read(node, budget)?);
    }
    let root = tables
        .remove(result)
        .ok_or_else(|| format!("unknown tree result {result:?}"))?;
    let mut leaves = Vec::new();
    let mut used = HashSet::new();
    for node in root.address {
        let leaf = tables
            .remove(node.as_str())
            .ok_or_else(|| format!("{result}: expected distinct leaf, got {node:?}"))?;
        let mut group = Vec::new();
        for name in leaf.address {
            let &index = pins
                .get(name.as_str())
                .ok_or_else(|| format!("{node}: expected tree input, got {name:?}"))?;
            if !used.insert(index) {
                return Err(format!("{node}: repeated leaf input {name:?}"));
            }
            group.push(index as usize);
        }
        group.sort_unstable();
        leaves.push((group, leaf));
    }
    if let Some(name) = tables.keys().next() {
        return Err(format!("unused leaf {name:?}"));
    }
    if let Some((name, _)) = pins.iter().find(|(_, index)| !used.contains(*index)) {
        return Err(format!("unused tree input {name:?}"));
    }
    // Keep each group contiguous in the mapper, ordered by the first
    // declared input of the group. Node order and pin spelling do not matter.
    leaves.sort_unstable_by_key(|(group, _)| group[0]);
    let mut widths = Vec::new();
    let mut roots = Vec::new();
    let mut fields = Vec::new();
    for (group, leaf) in &leaves {
        let mut logical = Vec::new();
        for &index in group {
            logical.push(inputs[index].as_str());
            ports.insert(format!("I{}", ports.len()), inputs[index].clone());
        }
        leaf.bind(&logical, &mut fields);
        widths.push(group.len().to_string());
        roots.push(leaf.name);
    }
    root.bind(&roots, &mut fields);
    let mut offsets = HashSet::new();
    for field in &fields {
        if !offsets.insert(field.offset) {
            return Err(format!(
                "aliased tree offset {}{}",
                field.offset,
                alias(field.offset)
            ));
        }
    }
    ports.insert("O".into(), output.into());
    Ok((format!("table_tree:{}", widths.join(",")), fields))
}
