//! Grow truth tables bottom-up. A cut names the wires at its boundary,
//! not the expressions that computed them. Register and RAM outputs are
//! always leaves, so absorption cannot move logic across a clock edge.
use super::{bus, Cell, Circuit, Net};
use crate::rtlil::bits::Logic;
use std::collections::HashMap;
use std::rc::Rc;

// Internal Boolean literals; physical constants become real cells at export.
pub(super) const LOW: Net = 0;
pub(super) const HIGH: Net = 1;

#[derive(Hash, PartialEq, Eq)]
struct Cut {
    pins: Vec<Net>,
    table: Vec<u8>,
}

impl Cut {
    fn build(mut pins: Vec<Net>, evaluate: impl Fn(&[Net], usize) -> u8) -> Self {
        pins.retain(|&pin| pin > HIGH);
        pins.sort_unstable();
        pins.dedup();
        let mut table: Vec<_> = (0..1 << pins.len())
            .map(|index| evaluate(&pins, index))
            .collect();
        // Eliminate don't-care inputs after tying pins together or to constants.
        for i in (0..pins.len()).rev() {
            let half = 1 << i;
            if table
                .chunks_exact(half * 2)
                .all(|row| row[..half] == row[half..])
            {
                pins.remove(i);
                let mut source = 0;
                table.retain(|_| {
                    source += 1;
                    (source - 1) & half == 0
                });
            }
        }
        Self { pins, table }
    }

    fn through(&self, input: Net, child: &Self, limit: usize) -> Option<Self> {
        let mut pins = self.pins.clone();
        pins.retain(|&net| net != input);
        for &net in &child.pins {
            if !pins.contains(&net) {
                if pins.len() == limit {
                    return None;
                }
                pins.push(net);
            }
        }
        Some(Self::build(pins, |pins, index| {
            let value = |net| pin_value(pins, index, net);
            let y = child.table[address(&child.pins, value)];
            self.table[address(&self.pins, |net| {
                if net == input {
                    y as usize
                } else {
                    value(net)
                }
            })]
        }))
    }
}

fn pin_value(pins: &[Net], index: usize, net: Net) -> usize {
    if net <= HIGH {
        net
    } else {
        (index >> pins.binary_search(&net).expect("cut contains this pin")) & 1
    }
}

fn address(pins: &[Net], sample: impl Fn(Net) -> usize) -> usize {
    pins.iter().rev().fold(0, |a, &net| 2 * a + sample(net))
}

pub(super) struct Network {
    limit: usize,
    cuts: Vec<Option<Rc<Cut>>>,
    reuse: HashMap<Rc<Cut>, Net>,
    pub cells: Vec<Cell>,
}

impl Network {
    pub fn new(limit: usize) -> Self {
        Self {
            limit,
            cuts: vec![None, None],
            reuse: HashMap::new(),
            cells: vec![],
        }
    }

    pub fn net(&mut self) -> Net {
        self.cuts.push(None);
        self.cuts.len() - 1
    }

    pub fn word(&mut self, width: usize) -> Vec<Net> {
        (0..width).map(|_| self.net()).collect()
    }

    fn function(&mut self, args: &[Net], truth: u8) -> Net {
        let mut cut = Cut::build(args.to_vec(), |pins, index| {
            let row = address(args, |net| pin_value(pins, index, net));
            (truth >> row) & 1
        });
        if cut.pins.len() > self.limit {
            // Only a three-variable selector on a two-input fabric needs
            // decomposition. Constant and aliased selectors were reduced above.
            let positive = self.and(args[0], args[1]);
            let negative = self.function(&[args[0], args[2]], 0b0100);
            return self.or(positive, negative);
        }
        loop {
            if cut.pins.is_empty() {
                return cut.table[0] as Net;
            }
            if cut.table == [0, 1] {
                return cut.pins[0];
            }
            if let Some(&net) = self.reuse.get(&cut) {
                return net;
            }
            // Newer gates depend only on older nets. Prefer the newest
            // absorbable child; each step strictly decreases the cut.
            let Some(merged) = cut
                .pins
                .iter()
                .rev()
                .find_map(|&input| cut.through(input, self.cuts[input].as_ref()?, self.limit))
            else {
                break;
            };
            cut = merged;
        }
        let net = self.net();
        let cut = Rc::new(cut);
        self.reuse.insert(Rc::clone(&cut), net);
        self.cuts[net] = Some(cut);
        net
    }

    pub fn and(&mut self, a: Net, b: Net) -> Net {
        self.function(&[a, b], 0b1000)
    }

    pub fn or(&mut self, a: Net, b: Net) -> Net {
        self.function(&[a, b], 0b1110)
    }

    pub fn dff(&mut self, name: String, clk: Net, d: Net, q: Net) {
        self.cells.push(Cell {
            name,
            kind: "dff".into(),
            inputs: [("CLK".into(), clk), ("D".into(), d)].into(),
            outputs: [("Q".into(), q)].into(),
            params: vec![],
        });
    }

    pub fn finish(self) -> Circuit {
        // Trace actual output cones, including feedback through state. Do
        // not spend resources on dead local bindings or absorbed LUTs.
        let mut driver = vec![None; self.cuts.len()];
        let mut keep = vec![false; self.cells.len()];
        let mut queue = Vec::new();
        for (i, cell) in self.cells.iter().enumerate() {
            for &net in cell.outputs.values() {
                driver[net] = Some(i);
            }
            if matches!(cell.kind.as_str(), "input" | "clock" | "output") {
                keep[i] = true;
                queue.extend(cell.inputs.values().copied());
            }
        }
        let mut seen = vec![false; self.cuts.len()];
        while let Some(net) = queue.pop() {
            if std::mem::replace(&mut seen[net], true) {
                continue;
            }
            if let Some(i) = driver[net] {
                if !std::mem::replace(&mut keep[i], true) {
                    queue.extend(self.cells[i].inputs.values().copied());
                }
            } else if let Some(cut) = &self.cuts[net] {
                queue.extend(cut.pins.iter().copied());
            }
        }
        let mut cells: Vec<_> = self
            .cells
            .into_iter()
            .zip(keep)
            .filter_map(|(cell, live)| live.then_some(cell))
            .collect();
        let rows = 1 << self.limit;
        for (net, cut) in self.cuts.into_iter().enumerate() {
            if !seen[net] || driver[net].is_some() {
                continue;
            }
            let (inputs, params) = if let Some(cut) = cut {
                (
                    bus("I", &cut.pins).collect(),
                    cut.table.repeat(rows / cut.table.len()),
                )
            } else {
                debug_assert!(net <= HIGH);
                (Default::default(), vec![net as u8; rows])
            };
            cells.push(Cell {
                name: format!("$lut{net}"),
                kind: "lut".into(),
                inputs,
                outputs: [("O".into(), net)].into(),
                params,
            });
        }
        // Repack live IDs after pruning; no reserved literal nets leak out.
        let mut ids = vec![usize::MAX; seen.len()];
        for (id, net) in cells
            .iter_mut()
            .flat_map(|c| c.outputs.values_mut())
            .enumerate()
        {
            ids[*net] = id;
            *net = id;
        }
        for net in cells.iter_mut().flat_map(|c| c.inputs.values_mut()) {
            *net = ids[*net];
            debug_assert_ne!(*net, usize::MAX);
        }
        Circuit { cells }
    }
}

impl Logic for Network {
    type Bit = Net;
    fn zero(&mut self) -> Net {
        LOW
    }
    fn one(&mut self) -> Net {
        HIGH
    }
    fn invert(&mut self, a: Net) -> Net {
        self.function(&[a], 0b01)
    }
    fn gate(&mut self, op: &'static str, a: Net, b: Net) -> Net {
        match op {
            "$_AND_" => self.and(a, b),
            "$_OR_" => self.or(a, b),
            "$_XOR_" => self.function(&[a, b], 0b0110),
            _ => unreachable!("unknown primitive in binary lowering"),
        }
    }
    fn choose(&mut self, sel: Net, t: Net, f: Net) -> Net {
        self.function(&[sel, t, f], 0b1101_1000)
    }
}
