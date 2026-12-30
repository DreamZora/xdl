//! Bind the checked memory nodes to disjoint regions in the runner's state.
//! A plane contains the registers followed by each bank's q and data words.
//! The second plane is omitted entirely when all memories have images.
use super::{Builder, Instruction, Interpreter, Value};
use crate::{
    ir::{Design, Id, Memory, ReadMode, Signal},
    sim::{ports, Circuit},
    Error,
};
use num_traits::ToPrimitive;
use std::fmt::Write;

#[derive(Debug)]
pub(in crate::sim::orc) struct Layout {
    banks: Vec<usize>,
    pub(super) words: usize,
    track: bool,
    faults: Vec<Fault>,
}

#[derive(Debug)]
enum Fault {
    Output(usize),
    Control(usize, Id, &'static str),
    Collision(usize),
}

impl Layout {
    pub(super) fn new(sim: &Interpreter<'_>) -> Self {
        // The interpreter already validated the sum of all depths and images
        // against its aggregate allocation limit.
        let mut words = sim.registers.len();
        let mut banks = Vec::new();
        for mem in &sim.circuit.design.memories {
            banks.push(words);
            words += 1 + mem.depth;
        }
        Self {
            banks,
            words,
            track: sim.circuit.track_bits,
            faults: Vec::new(),
        }
    }

    pub(super) fn fallible(&self) -> bool {
        self.track || !self.faults.is_empty()
    }

    fn end(&self) -> usize {
        self.words * if self.track { 2 } else { 1 }
    }

    pub(in crate::sim::orc) fn initial(&self, design: &Design) -> Vec<u128> {
        let mut state = vec![0; self.end() + if self.faults.is_empty() { 0 } else { 3 }];
        for (&q, m) in self.banks.iter().zip(&design.memories) {
            if let Some(image) = &m.initial {
                for (word, value) in state[q + 1..].iter_mut().zip(image.iter()) {
                    *word = value.to_u128().expect("validated image width");
                }
            } else {
                let start = self.words + q + 1;
                state[start..start + m.depth].fill(u128::MAX >> (128 - m.width));
            }
        }
        state
    }

    // The JIT stops at the first fault, before executing any later edge.
    pub(in crate::sim::orc) fn error(
        &self,
        state: &mut [u128],
        design: &Design,
        outputs: &[&Signal],
    ) -> Option<(usize, Error)> {
        let [row, reason, address] = &mut state[self.end()..] else {
            return None;
        };
        let index = (std::mem::take(row) as usize).checked_sub(1)?;
        let error = match self.faults[*reason as usize] {
            Fault::Output(i) => ports::unknown_output(outputs[i]),
            Fault::Control(i, node, role) => {
                ports::unknown_control(&design.memories[i], design.nodes[node].at, role)
            }
            Fault::Collision(i) => ports::collision(&design.memories[i], *address),
        };
        Some((index, error))
    }

    fn guard(&mut self, b: &mut Builder, condition: &Value, fault: Fault, address: Option<&Value>) {
        let id = self.faults.len();
        self.faults.push(fault);
        writeln!(
            b.ir,
            "  br {}, label %failed{id}, label %ok{id}\nfailed{id}:",
            condition
        )
        .unwrap();
        let row = b.value(64, format_args!("add i64 %row, 1"));
        b.store("%state", self.end(), &row);
        b.store(
            "%state",
            self.end() + 1,
            &Value {
                width: 128,
                name: id.to_string(),
            },
        );
        if let Some(value) = address {
            b.store("%state", self.end() + 2, value);
        }
        writeln!(b.ir, "  ret void\nok{id}:").unwrap();
    }
}

// The checked address is at most usize::BITS wide. Clamp it *before* every
// load or store, including disabled writes and non-power-of-two depths.
impl Builder {
    fn cell(&mut self, base: usize, depth: usize, address: &Value) -> (String, Value) {
        let addr = self.cast(address, 64);
        let valid = self.value(1, format_args!("icmp ult {addr}, {depth}"));
        let safe = self.value(64, format_args!("select {valid}, {addr}, i64 0"));
        let offset = self.value(64, format_args!("add {safe}, {}", base + 1));
        (
            self.emit(format_args!("getelementptr i128, ptr %state, {offset}")),
            valid,
        )
    }

    fn mux(&mut self, cond: &Value, yes: &Value, no: &Value) -> Value {
        self.value(yes.width, format_args!("select {cond}, {yes}, {no}"))
    }

    fn read_word(&mut self, base: usize, mem: &Memory, address: &Value) -> Value {
        let (ptr, valid) = self.cell(base, mem.depth, address);
        let word = self.load(&ptr, 0, mem.width);
        self.value(
            mem.width,
            format_args!("select {valid}, {word}, i{} 0", mem.width),
        )
    }
}

impl Layout {
    fn sample(
        &self,
        b: &mut Builder,
        i: usize,
        mem: &Memory,
        addr: &Value,
        addr_x: Option<&Value>,
    ) -> (Value, Option<Value>) {
        let q = self.banks[i];
        let value = b.read_word(q, mem, addr);
        let x = addr_x.map(|x| {
            let mask = b.read_word(q + self.words, mem, addr);
            let unknown = b.any_bit(x);
            b.value(
                mem.width,
                format_args!("select {unknown}, i{} -1, {mask}", mem.width),
            )
        });
        (value, x)
    }

    pub(super) fn settle(
        &self,
        b: &mut Builder,
        c: &Circuit<'_>,
        slots: &mut [Value],
        x: &mut [Value],
    ) {
        for (id, &op) in c.program.code.iter().enumerate() {
            if let Instruction::Read(i, address) = op {
                let m = &c.design.memories[i];
                let (word, unknown) = match address {
                    Some(a) => self.sample(b, i, m, &slots[a], x.get(a)),
                    None => (
                        b.load("%state", self.banks[i], m.width),
                        self.track
                            .then(|| b.load("%state", self.banks[i] + self.words, m.width)),
                    ),
                };
                slots[id] = word;
                if let Some(mask) = unknown {
                    x[id] = mask;
                }
            } else {
                slots[id] = b.eval(op, slots);
                if self.track {
                    x[id] = b.propagate(op, slots, x);
                }
            }
        }
    }

    pub(super) fn observe(
        &mut self,
        b: &mut Builder,
        c: &Circuit<'_>,
        slots: &[Value],
        x: &[Value],
        offset: usize,
    ) {
        for (i, &(_, slot)) in c.outputs.iter().enumerate() {
            if self.track {
                let invalid = b.any_bit(&x[slot]);
                self.guard(b, &invalid, Fault::Output(i), None);
            }
            b.store("%outputs.row", offset + i, &slots[slot]);
        }
    }

    // Validate *all* controls first. An invalid second bank must not cause
    // a partial write to the first. A masked-out write needs no address.
    pub(super) fn validate(
        &mut self,
        b: &mut Builder,
        c: &Circuit<'_>,
        slots: &[Value],
        x: &[Value],
        capture: &Value,
    ) {
        let v = |node: Id| &slots[c.program.nodes[node]];
        for (i, m) in c.design.memories.iter().enumerate() {
            if !self.track && m.read.mode != ReadMode::Disjoint {
                continue;
            }
            let mut check = |b: &mut Builder, gate: &Value, node: Id, role| {
                if self.track {
                    let unknown = b.any_bit(&x[c.program.nodes[node]]);
                    let invalid = b.bit_op("and", gate, &unknown);
                    self.guard(b, &invalid, Fault::Control(i, node, role), None);
                }
            };
            if let Some(enable) = m.read.enable {
                check(b, capture, enable, "read enable");
            }
            let Some(w) = &m.write else { continue };
            check(b, capture, w.enable, "write enable");
            let mut active = b.bit_op("and", capture, v(w.enable));
            if let Some(mask) = w.mask {
                check(b, &active, mask, "write mask");
                let selected = b.any_bit(v(mask));
                active = b.bit_op("and", &active, &selected);
            }
            check(b, &active, w.address, "write address");
            if m.read.mode == ReadMode::Disjoint {
                let write = b.cast(v(w.address), 64);
                let valid = b.value(1, format_args!("icmp ult {write}, {}", m.depth));
                let read = b.bit_op("and", &valid, v(m.read.enable.expect("registered read")));
                let both = b.bit_op("and", &active, &read);
                check(b, &both, m.read.address, "disjoint read address");
                let same = b.value(
                    1,
                    format_args!("icmp eq {}, {}", v(w.address), v(m.read.address).name),
                );
                let collision = b.bit_op("and", &both, &same);
                self.guard(b, &collision, Fault::Collision(i), Some(&write));
            }
        }
    }

    pub(super) fn commit(
        &self,
        b: &mut Builder,
        c: &Circuit<'_>,
        slots: &[Value],
        x: &[Value],
        capture: &Value,
    ) {
        let v = |node: Id| &slots[c.program.nodes[node]];
        for (i, m) in c.design.memories.iter().enumerate() {
            // Both planes use pre-edge operands, even for a read_new that
            // observes the updated cells. Reset clears only q.
            let q = self.banks[i];
            let sample = |b: &mut Builder| {
                let addr = m.read.address;
                let (value, mask) = self.sample(b, i, m, v(addr), x.get(c.program.nodes[addr]));
                let enable = v(m.read.enable.expect("registered read"));
                for (offset, word) in [(q, Some(value)), (q + self.words, mask)] {
                    if let Some(word) = word {
                        let old = b.load("%state", offset, m.width);
                        let next = b.mux(enable, &word, &old);
                        let result = b.value(
                            m.width,
                            format_args!("select {capture}, {next}, i{} 0", m.width),
                        );
                        b.store("%state", offset, &result);
                    }
                }
            };
            if matches!(m.read.mode, ReadMode::Old | ReadMode::Disjoint) {
                sample(b);
            }
            if let Some(w) = &m.write {
                let active = b.bit_op("and", capture, v(w.enable));
                let write = |b: &mut Builder, base: usize, plane: &[Value]| {
                    let (ptr, valid) = b.cell(base, m.depth, v(w.address));
                    let enabled = b.bit_op("and", &active, &valid);
                    let old = b.load(&ptr, 0, m.width);
                    let data = &plane[c.program.nodes[w.data]];
                    let next = if let Some(mask) = w.mask {
                        let diff = b.bit_op("xor", &old, data);
                        let replace = b.bit_op("and", &diff, v(mask));
                        b.bit_op("xor", &old, &replace)
                    } else {
                        data.clone()
                    };
                    let result = b.mux(&enabled, &next, &old);
                    b.store(&ptr, 0, &result);
                };
                write(b, q, slots);
                if self.track {
                    write(b, q + self.words, x);
                }
            }
            if m.read.mode == ReadMode::New {
                sample(b);
            }
        }
    }
}
