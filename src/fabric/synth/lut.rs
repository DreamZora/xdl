//! Grow truth tables bottom-up. A cut names the wires at its boundary,
//! not the expressions that computed them. Register and RAM outputs are
//! always leaves, so absorption cannot move logic across a clock edge.
use super::{bus, Cell, Circuit, Clock, Net, ResetPin};
use crate::fabric::{register_kind, ResetControl};
use crate::rtlil::bits::Logic;
use std::collections::HashMap;
use std::rc::Rc;

// Internal Boolean literals; physical constants become real cells at export.
pub(super) const LOW: Net = 0;
pub(super) const HIGH: Net = 1;

#[derive(Clone, Hash, PartialEq, Eq)]
pub(super) struct Cut {
    pub pins: Vec<Net>,
    pub table: Vec<u8>,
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

    pub(super) fn through(
        &self,
        input: Net,
        child: &Self,
        limit: usize,
        reserve: impl FnOnce(usize) -> bool,
    ) -> Option<Self> {
        let mut pins = self.pins.clone();
        pins.retain(|&net| net != input);
        for &net in &child.pins {
            if !pins.contains(&net) {
                if pins.len() >= limit {
                    return None;
                }
                pins.push(net);
            }
        }
        if !reserve(1usize << pins.len()) {
            return None;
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

    // The upper child already uses the entire address budget. Substituting
    // it while the lower child still occupies a pin would require a spurious
    // extra input. Combine both equations on the same boundary instead.
    pub(super) fn on_shared_boundary(
        &self,
        lower: &Self,
        upper: &Self,
        reserve: impl FnOnce(usize) -> bool,
    ) -> Option<Self> {
        if !lower.pins.iter().all(|p| upper.pins.contains(p)) || !reserve(upper.table.len()) {
            return None;
        }
        Some(Self::build(upper.pins.clone(), |pins, row| {
            let lower_row = address(&lower.pins, |net| pin_value(pins, row, net));
            let index = lower.table[lower_row] | (upper.table[row] << 1);
            self.table[usize::from(index)]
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
    keep_gates: bool,
    cuts: Vec<Option<Rc<Cut>>>,
    reuse: HashMap<Rc<Cut>, Net>,
    pub cells: Vec<Cell>,
}

struct Live {
    keep: Vec<bool>,
    seen: Vec<bool>,
    driver: Vec<Option<usize>>,
}

impl Network {
    pub fn new(limit: usize) -> Self {
        Self {
            limit,
            keep_gates: false,
            cuts: vec![None, None],
            reuse: HashMap::new(),
            cells: vec![],
        }
    }

    // The two-input graph is an internal basis, independent of whether
    // any physical site can implement a two-input table.
    pub fn gates() -> Self {
        Self {
            keep_gates: true,
            ..Self::new(2)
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
        // Keep the gate boundary for later covers but still use local
        // reductions, e.g. proving mutually exclusive memory enables.
        let gate = self.keep_gates.then(|| cut.clone());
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
            let Some(merged) = cut.pins.iter().rev().find_map(|&input| {
                cut.through(input, self.cuts[input].as_ref()?, self.limit, |_| true)
            }) else {
                break;
            };
            cut = merged;
        }
        let net = self.net();
        let cut = Rc::new(gate.unwrap_or(cut));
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

    // Prove the *pair* of control equations on the same two wires. Checking
    // mutual exclusion alone would let independent read/write guards vanish.
    pub fn shared_controls(&self, read: Net, write: Net, write_high: bool) -> Option<(Net, Net)> {
        if !self.keep_gates {
            return None;
        }
        let boundary = |net: Net| {
            let mut cut = self.cuts[net].as_deref()?.clone();
            let [a, b] = *cut.pins.as_slice() else {
                return None;
            };
            // Fold local input inversions; don't expand an upstream
            // condition which can itself drive the shared enable.
            for input in [a, b] {
                if let Some(inv) = self.cuts[input].as_deref().filter(|c| c.pins.len() == 1) {
                    cut = cut.through(input, inv, 2, |_| true)?;
                }
            }
            Some(cut)
        };
        let r = boundary(read)?;
        let w = boundary(write)?;
        if r.pins != w.pins || r.pins.len() != 2 {
            return None;
        }
        for en in 0..2 {
            let we = 1 - en;
            if (0..4).all(|row| {
                let enabled = row & (1 << en) != 0;
                let writing = (row & (1 << we) != 0) == write_high;
                r.table[row] == u8::from(enabled && !writing)
                    && w.table[row] == u8::from(enabled && writing)
            }) {
                return Some((r.pins[en], r.pins[we]));
            }
        }
        None
    }

    // Each cover gets its own cells and can append local cuts without
    // changing the shared gates. No need to copy the interning table.
    pub fn fork_for_cover(&self) -> Self {
        Self {
            cuts: self.cuts.clone(),
            cells: self.cells.clone(),
            ..Self::gates()
        }
    }

    pub fn inverts(&self, net: Net, input: Net) -> bool {
        self.cuts[net]
            .as_ref()
            .is_some_and(|cut| cut.pins == [input] && cut.table == [1, 0])
    }

    pub fn toggle(&mut self, q: Net, enable: Net, high: bool) -> Net {
        self.function(&[q, enable], if high { 0b0110 } else { 0b1001 })
    }

    // A retained gate boundary can make an intermediate cut too large:
    // (request & !write) & write first exposes request, !write and write.
    // Prove exclusion independently of the physical cut size. A required
    // output implies only inputs fixed in every matching truth-table row.
    pub fn exclusive(&mut self, a: Net, b: Net) -> bool {
        let reduced = self.and(a, b) == LOW;
        if reduced || !self.keep_gates {
            return reduced;
        }
        let mut required = HashMap::from([(LOW, 0u8), (HIGH, 1u8)]);
        let mut pending = vec![(a, 1), (b, 1)];
        while let Some((net, value)) = pending.pop() {
            if let Some(previous) = required.insert(net, value) {
                if previous != value {
                    return true;
                }
                continue;
            }
            let Some(cut) = &self.cuts[net] else {
                continue;
            };
            let mut rows = cut
                .table
                .iter()
                .enumerate()
                .filter_map(|(row, &bit)| (bit == value).then_some(row));
            let Some(first) = rows.next() else {
                return true;
            };
            let varying = rows.fold(0, |mask, row| mask | (first ^ row));
            for (i, &input) in cut.pins.iter().enumerate() {
                if (varying >> i) & 1 == 0 {
                    pending.push((input, ((first >> i) & 1) as u8));
                }
            }
        }
        false
    }

    pub fn dff(&mut self, name: String, clk: Net, d: Net, q: Net, falling: bool) {
        self.cells.push(Cell {
            name,
            kind: register_kind(falling, None, None),
            inputs: [("CLK".into(), clk), ("D".into(), d)].into(),
            outputs: [("Q".into(), q)].into(),
            params: vec![],
        });
    }

    pub fn adff(
        &mut self,
        name: String,
        clock: Clock,
        d: Net,
        q: Net,
        reset: ResetPin,
        value: bool,
    ) {
        self.cells.push(Cell {
            name,
            kind: register_kind(
                clock.falling,
                Some(ResetControl {
                    asynchronous: true,
                    active_high: reset.active_high,
                    value,
                }),
                None,
            ),
            inputs: [
                ("CLK".into(), clock.pin),
                ("D".into(), d),
                ("ARST".into(), reset.pin),
            ]
            .into(),
            outputs: [("Q".into(), q)].into(),
            params: vec![],
        });
    }

    fn trace(&self) -> Live {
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
        Live { keep, seen, driver }
    }

    pub fn live_cells(&self) -> Vec<bool> {
        self.trace().keep
    }

    pub fn live(mut self) -> (Vec<Cell>, Vec<Option<Rc<Cut>>>) {
        let Live { keep, seen, driver } = self.trace();
        let cells: Vec<_> = self
            .cells
            .into_iter()
            .zip(keep)
            .filter_map(|(cell, live)| live.then_some(cell))
            .collect();
        for (net, cut) in self.cuts.iter_mut().enumerate() {
            if !seen[net] || driver[net].is_some() {
                *cut = None;
            } else if net <= HIGH {
                *cut = Some(Rc::new(Cut {
                    pins: vec![],
                    table: vec![net as u8],
                }));
            }
        }
        (cells, self.cuts)
    }

    pub fn finish(self) -> Circuit {
        let rows = 1 << self.limit;
        let (mut cells, cuts) = self.live();
        let nets = cuts.len();
        for (net, cut) in cuts.into_iter().enumerate() {
            if let Some(cut) = cut {
                cells.push(cut.cell(net, "lut", cut.table.repeat(rows / cut.table.len())));
            }
        }
        repack(cells, nets)
    }
}

impl Cut {
    pub(super) fn cell(&self, net: Net, kind: &str, params: Vec<u8>) -> Cell {
        Cell {
            name: format!("$lut{net}"),
            kind: kind.into(),
            inputs: bus("I", &self.pins).collect(),
            outputs: [("O".into(), net)].into(),
            params,
        }
    }
}

// Repack live IDs after pruning; no reserved literal nets leak out.
pub(super) fn repack(mut cells: Vec<Cell>, nets: usize) -> Circuit {
    let mut ids = vec![usize::MAX; nets];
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
