//! A root table sees one bit from each leaf, not all physical input pins.
//! A group of pins fits one leaf iff fixing those pins produces at most two
//! distinct functions of the remaining pins. The classes are the leaf truth;
//! picking a representative of each class then gives the root truth.
use super::lut::Cut;
use super::{Cell, Net};
use crate::fabric::Site;

pub(super) struct Shape {
    widths: Vec<usize>,
    pub arity: usize,
}

impl Shape {
    pub fn read(site: &Site) -> Result<Self, String> {
        let invalid = || format!("{}: invalid table tree {}", site.name, site.kind);
        let widths = site
            .kind
            .strip_prefix("table_tree:")
            .ok_or_else(invalid)?
            .split(',')
            .map(|s| {
                s.parse::<usize>()
                    .ok()
                    .filter(|&n| n != 0 && n.to_string() == s)
                    .ok_or_else(invalid)
            })
            .collect::<Result<Vec<_>, _>>()?;
        // Count only the actual tables. A legal tree can have many more
        // inputs than would be feasible as one dense truth table.
        let rows = widths
            .iter()
            .copied()
            .chain([widths.len()])
            .try_fold(0usize, |total, width| {
                total.checked_add(1usize.checked_shl(u32::try_from(width).ok()?)?)
            })
            .ok_or_else(invalid)?;
        if site.params.len() != rows {
            return Err(format!(
                "{}: table tree needs {rows} parameter rows, got {}",
                site.name,
                site.params.len()
            ));
        }
        let arity = widths.iter().sum();
        if site.pins.len() != arity + 1
            || !site.pins.contains_key("O")
            || (0..arity).any(|i| !site.pins.contains_key(&format!("I{i}")))
        {
            return Err(format!("{}: expected {arity} inputs and O", site.name));
        }
        Ok(Self { widths, arity })
    }

    pub fn fit(&self, cut: &Cut, budget: &mut usize) -> Option<Plan> {
        if cut.pins.len() > self.arity {
            return None;
        }
        let mut plan = Plan(Vec::new());
        plan.partition(&cut.table, &self.widths, cut.table.len() - 1, budget)
            .then_some(plan)
    }
}

/// Validate the complete logical interface of a compact tree site, even
/// when the current design would not exercise all of its pins or tables.
pub fn validate_tree(site: &Site) -> Result<(), String> {
    Shape::read(site).map(drop)
}

struct Leaf {
    mask: usize,
    width: usize,
    truth: Vec<u8>,
    one: usize,
}

// Increasing packed addresses, expanded to their original cut bit positions.
fn subsets(mask: usize) -> impl Iterator<Item = usize> {
    std::iter::successors(Some(0usize), move |&n| {
        (n != mask).then(|| n.wrapping_sub(mask) & mask)
    })
}

impl Leaf {
    fn encode(table: &[u8], width: usize, mask: usize) -> Option<Self> {
        let rest = table.len() - 1 - mask;
        let mut one = None;
        let mut truth = Vec::new();
        for row in subsets(mask) {
            let same = |other| subsets(rest).all(|r| table[row | r] == table[other | r]);
            if same(0) {
                truth.push(0);
            } else if same(*one.get_or_insert(row)) {
                truth.push(1);
            } else {
                return None;
            }
        }
        Some(Self {
            mask,
            width,
            truth,
            one: one.unwrap_or(0),
        })
    }
}

pub(super) struct Plan(Vec<Leaf>);

impl Plan {
    fn partition(
        &mut self,
        table: &[u8],
        widths: &[usize],
        available: usize,
        budget: &mut usize,
    ) -> bool {
        let Some((&width, remaining)) = widths.split_first() else {
            return available == 0;
        };
        let capacity: usize = remaining.iter().sum();
        for mask in subsets(available) {
            // Charge enumeration as well as actual cofactor comparisons.
            if *budget == 0 {
                break;
            }
            *budget -= 1;
            let unused = available ^ mask;
            if mask.count_ones() as usize > width || unused.count_ones() as usize > capacity {
                continue;
            }
            let Some(left) = budget.checked_sub(table.len()) else {
                *budget = 0;
                break;
            };
            *budget = left;
            if let Some(leaf) = Leaf::encode(table, width, mask) {
                self.0.push(leaf);
                if self.partition(table, remaining, unused, budget) {
                    return true;
                }
                self.0.pop();
            }
        }
        false
    }

    pub fn cell(&self, cut: &Cut, net: Net, kind: &str) -> Cell {
        let mut cell = cut.cell(net, kind, Vec::new());
        cell.inputs.clear();
        let mut start = 0;
        for leaf in &self.0 {
            let mut pin = start;
            for (i, &source) in cut.pins.iter().enumerate() {
                if leaf.mask & (1 << i) != 0 {
                    cell.inputs.insert(format!("I{pin}"), source);
                    pin += 1;
                }
            }
            // An unconnected high pin must not affect the result.
            let copies = (1 << leaf.width) / leaf.truth.len();
            cell.params.extend(leaf.truth.repeat(copies));
            start += leaf.width;
        }
        for row in 0..1usize << self.0.len() {
            let mut source = 0;
            for (i, leaf) in self.0.iter().enumerate() {
                if row & (1 << i) != 0 {
                    source |= leaf.one;
                }
            }
            cell.params.push(cut.table[source]);
        }
        cell
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn two_of_four_requires_more_than_one_binary_tree() {
        let shape = Shape {
            widths: vec![2, 2],
            arity: 4,
        };
        let cut = Cut {
            pins: (0..4).collect(),
            table: (0..16u32).map(|i| u8::from(i.count_ones() == 2)).collect(),
        };
        let mut budget = 1 << 12;
        assert!(shape.fit(&cut, &mut budget).is_none());
        assert_ne!(budget, 0);
    }

    #[test]
    fn asymmetric_leaves_recover_permuted_pins_and_ignore_unused_inputs() {
        let shape = Shape {
            widths: vec![1, 3, 2],
            arity: 6,
        };
        let cut = Cut {
            pins: (0..5).collect(),
            table: (0..32)
                .map(|x| u8::from((x & 21 == 21) ^ (x & 10 != 0)))
                .collect(),
        };
        let mut budget = 1 << 16;
        let plan = shape.fit(&cut, &mut budget).unwrap();
        let cell = plan.cell(&cut, 5, "table_tree:1,3,2");
        assert_eq!(cell.params.len(), 22);
        assert_eq!(cell.inputs.len(), 5);
        for x in 0..32usize {
            for floating in [0, 1] {
                let pin = |i| {
                    cell.inputs
                        .get(&format!("I{i}"))
                        .map_or(floating, |&net| (x >> net) & 1)
                };
                let a = cell.params[pin(0)];
                let b = cell.params[2 + pin(1) + 2 * pin(2) + 4 * pin(3)];
                let c = cell.params[10 + pin(4) + 2 * pin(5)];
                let y = cell.params[14 + usize::from(a + 2 * b + 4 * c)];
                assert_eq!(y, cut.table[x]);
            }
        }
    }
}
