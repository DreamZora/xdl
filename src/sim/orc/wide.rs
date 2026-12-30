//! Large graphs use a word-addressed settle function in both clocking modes.
//! Slots are sized independently; one long bus need not widen every control.
//! The graph and instruction offsets are compiled once. Only external slots
//! enter the arena and only sampled roots leave it at a clock boundary.
mod emit;
mod limbs;
mod runtime;

use super::{lower, native};
use crate::sim::{plan::Instruction, storage, word::State, Bank, Circuit};
use crate::{Error, Result};
use num_bigint::BigUint;

#[derive(Clone, Copy, Debug)]
struct Slot {
    offset: usize,
    bits: usize,
}

impl Slot {
    fn len(self) -> usize {
        self.bits.div_ceil(64)
    }

    fn range(self) -> std::ops::Range<usize> {
        self.offset..self.offset + self.len()
    }
}

#[derive(Debug)]
pub(super) struct Layout {
    slots: Vec<Slot>,
    external: usize,
    export: Vec<usize>,
    words: usize,
    pub(super) batch_rows: usize,
}

pub(super) fn lower(c: &Circuit<'_>, explicit: bool) -> Result<(String, Layout)> {
    let p = &c.program;
    let mut widths = vec![0; p.slots];
    for (node, &slot) in c.design.nodes.iter().zip(&p.nodes) {
        widths[slot] = node.ty.width();
    }
    // Port reads are inserted even when no later node refers to them.
    for (i, op) in p.code.iter().enumerate() {
        if let Instruction::Read(bank, _) = *op {
            widths[i] = c.design.memories[bank].width;
        }
    }
    for (width, pin) in widths[p.external..]
        .iter_mut()
        .zip(storage(c.design, explicit))
    {
        *width = pin.ty.width();
    }
    let mut words = 0;
    let mut slots = Vec::with_capacity(p.slots);
    for bits in widths {
        let slot = Slot {
            offset: words,
            bits,
        };
        assert!(bits > 0);
        words += slot.len();
        slots.push(slot);
    }
    // This is an aggregate scratch budget, not a limit on any port width.
    let bytes = words * 8 * if c.track_bits { 2 } else { 1 };
    if bytes > 256 << 20 {
        return Err(Error::new(
            c.design.at,
            "E_TARGET",
            format!("ORC settle needs {bytes} bytes, exceeding the 256 MiB scratch budget"),
        ));
    }
    // Packed traces may repeat a single slot many times (e.g. a wide
    // status bus exposed on multiple ports). Count ports, not producers.
    let cells = |(pin, _): &(&crate::ir::Signal, usize)| pin.ty.width().div_ceil(128);
    let stride =
        c.inputs.iter().map(cells).sum::<usize>() + 2 * c.outputs.iter().map(cells).sum::<usize>();
    let batch_rows = (256 << 20) / size_of::<u128>() / stride.max(1);
    let export = lower::event::exports(c)
        .into_iter()
        .take(p.code.len())
        .enumerate()
        .filter_map(|(id, yes)| yes.then_some(id))
        .collect();
    let ir = emit::compile(&p.code, &slots, c.track_bits);
    Ok((
        ir,
        Layout {
            slots,
            external: p.external,
            export,
            words,
            batch_rows,
        },
    ))
}

pub(in crate::sim) struct Runner<'a> {
    layout: &'a Layout,
    kernel: &'a native::Kernel,
    values: Vec<u64>,
    unknown: Vec<u64>,
}

fn write_digits(dst: &mut [u64], value: &BigUint) {
    let mut words = value.iter_u64_digits();
    for limb in dst {
        *limb = words.next().unwrap_or(0);
    }
    debug_assert_eq!(words.next(), None);
}

impl Layout {
    pub(super) fn bind<'a>(&'a self, kernel: &'a native::Kernel, c: &Circuit<'_>) -> Runner<'a> {
        let Bank::Big(state) = &c.bank else {
            unreachable!()
        };
        let mut values = vec![0; self.words];
        for &node in &c.program.constants {
            let i = c.program.nodes[node];
            write_digits(&mut values[self.slots[i].range()], &state.values[i]);
        }
        Runner {
            layout: self,
            kernel,
            values,
            unknown: if c.track_bits {
                vec![0; self.words]
            } else {
                Vec::new()
            },
        }
    }
}

impl Runner<'_> {
    pub(super) fn run(&mut self, state: &mut State<BigUint>) {
        let layout = self.layout;
        for (i, slot) in layout.slots.iter().enumerate().skip(layout.external) {
            write_digits(&mut self.values[slot.range()], &state.values[i]);
            if !self.unknown.is_empty() {
                write_digits(&mut self.unknown[slot.range()], &state.unknown[i]);
            }
        }
        // SAFETY: layout and kernel come from this plan. Each plane owns
        // layout.words u64s, except the unused mask plane of known graphs.
        // The first pointer borrows the read-only banks for this call.
        unsafe {
            self.kernel.run(
                state.memories.as_ptr().cast(),
                self.values.as_mut_ptr().cast(),
                self.unknown.as_mut_ptr().cast(),
                1,
                0,
            );
        }
        for &i in &layout.export {
            let slot = layout.slots[i];
            super::assign_digits(&mut state.values[i], &self.values[slot.range()]);
            if !self.unknown.is_empty() {
                super::assign_digits(&mut state.unknown[i], &self.unknown[slot.range()]);
            }
        }
    }
}

// Rows were validated and packed by Orc::push. No name maps, model
// dispatch or instruction decoding in the inner loop. Clocks, validation
// of sampled controls and atomic commits are shared with explicit events.
pub(super) fn replay(
    sim: &mut crate::sim::Interpreter<'_>,
    batch: &super::OrcInputs<'_>,
    data: &mut [u128],
    width: usize,
) -> Option<(usize, Error)> {
    let mut inputs = batch.data.as_slice();
    let domain = sim.circuit.design.domains.values().next();
    let reset_slot = domain.map(|d| {
        sim.circuit
            .inputs
            .iter()
            .find(|(s, _)| Some(&s.name) == d.reset.as_ref())
            .unwrap()
            .1
    });
    for row in 0..batch.rows {
        let Bank::Big(state) = &mut sim.circuit.bank else {
            unreachable!()
        };
        for &(signal, i) in &sim.circuit.inputs {
            let words = inputs.split_off(..signal.ty.width().div_ceil(128)).unwrap();
            super::unpack(&mut state.values[i], words);
        }
        use num_traits::One;
        let reset = domain
            .zip(reset_slot)
            .is_some_and(|(d, id)| state.values[id].is_one() == d.active_high);
        if let Err(error) = sim.advance_driven(false, reset, |c, before| {
            let Bank::Big(state) = &c.bank else {
                unreachable!()
            };
            let start = (2 * row + usize::from(!before)) * width;
            let mut out = data[start..start + width].iter_mut();
            for &(signal, i) in &c.outputs {
                for word in super::chunks(&state.values[i], signal.ty.width()) {
                    *out.next().unwrap() = word;
                }
            }
        }) {
            return Some((row, error));
        }
    }
    None
}
