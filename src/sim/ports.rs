//! Connect the checked port nodes to the instance-local RAM/ROM banks.
//! All edge inputs address settled slots. No active edge reads a word or
//! register that has just been written by another port.
use super::events::Action;
use super::memory::{Memory, Read, Write};
use super::word::State;
use super::{with_bank, Bank, Circuit, Design, Error, Program, Result, Word};
use crate::ir::{Id, ReadMode};
use num_traits::Zero;
use std::ops::{BitAnd, BitOr, BitXor};

fn port_error(
    m: &crate::ir::Memory,
    at: crate::Span,
    code: &'static str,
    message: String,
) -> Error {
    let mut error = Error::new(at, code, message);
    error.source = Some(m.source.to_string());
    error
}

pub(super) fn unknown_output(signal: &super::Signal) -> Error {
    Error::new(
        signal.at,
        "E_UNINITIALIZED",
        format!(
            "unknown bits on output {}, use --events to observe uninitialized data",
            signal.name
        ),
    )
}

pub(super) fn unknown_control(m: &crate::ir::Memory, at: crate::Span, role: &str) -> Error {
    port_error(
        m,
        at,
        "E_UNINITIALIZED",
        format!("unknown {role} for memory {}", m.name),
    )
}

pub(super) fn collision(m: &crate::ir::Memory, address: impl std::fmt::Display) -> Error {
    port_error(
        m,
        m.read.at,
        "E_RAM_COLLISION",
        format!(
            "simultaneous read and write to {} at address {address}",
            m.name
        ),
    )
    .related(&m.source, m.write.as_ref().expect("write port").at)
}

impl Circuit<'_> {
    pub(super) fn settle_implicit(&mut self) -> Result<()> {
        if !self.track_bits {
            self.settle();
            return Ok(());
        }
        self.settle_tracked();
        with_bank!(&self.bank, state => {
            for &(signal, slot) in &self.outputs {
                if !state.unknown[slot].is_zero() {
                    return Err(unknown_output(signal));
                }
            }
        });
        Ok(())
    }
}

impl<T: Word> State<T> {
    pub(super) fn init_memories(&mut self, design: &Design) -> Result<()> {
        if design.memories.is_empty() {
            return Ok(());
        }
        // Apply an aggregate limit before allocating replicated banks. Widths
        // in a single program can differ, but share one arithmetic type.
        let mut available = Memory::<T>::BYTE_LIMIT;
        for m in &design.memories {
            if m.width == 0 || m.width > T::MAX_BITS {
                return Err(port_error(
                    m,
                    m.width_at,
                    "E_TARGET",
                    format!("invalid interpreter word width for {}", m.name),
                ));
            }
            let slot = Memory::<T>::word_bytes(m.width);
            if m.depth > available / slot {
                return Err(port_error(
                    m,
                    m.depth_at,
                    "E_TARGET",
                    format!("{} exceeds 64 MiB interpreter memory budget", m.name),
                ));
            }
            available -= m.depth * slot;
        }
        for m in &design.memories {
            let mode = match m.read.mode {
                ReadMode::Now => Read::Now,
                ReadMode::New => Read::New,
                ReadMode::Old | ReadMode::Disjoint => Read::Old,
            };
            let initial = m.initial.as_ref().map(|data| {
                data.iter()
                    .map(|value| {
                        let mut word = T::zero();
                        word.load(value);
                        word
                    })
                    .collect::<Vec<_>>()
            });
            let bank = if m.write.is_some() {
                Memory::ram(m.width, m.depth, mode, initial.as_deref())
            } else {
                Memory::rom(
                    m.width,
                    m.depth,
                    mode,
                    initial.as_deref().unwrap_or_default(),
                )
            };
            self.memories.push(bank.map_err(|e| {
                port_error(
                    m,
                    m.at,
                    "E_TARGET",
                    format!("cannot simulate {}: {e:?}", m.name),
                )
            })?);
        }
        Ok(())
    }

    // The callback selects read and write edges independently.
    pub(super) fn commit_memories(
        &mut self,
        design: &Design,
        program: &Program,
        action: impl Fn(usize) -> (Action, Action),
    ) -> Result<bool>
    where
        for<'b> &'b T: BitAnd<Output = T> + BitOr<Output = T> + BitXor<Output = T>,
        T: BitOr<Output = T>,
    {
        if self.memories.is_empty() {
            return Ok(false);
        }
        let v = |node: Id| &self.values[program.nodes[node]];
        let x = |node: Id| self.unknown.get(program.nodes[node]);
        // Reject controls outside the current storage contract before the
        // first state update, including when another bank has a valid write.
        for (i, m) in design.memories.iter().enumerate() {
            if self.unknown.is_empty() && m.read.mode != ReadMode::Disjoint {
                continue;
            }
            let (read, write) = action(i);
            let check = |node: Id, role: &str| {
                if x(node).is_some_and(|bits| !bits.is_zero()) {
                    return Err(unknown_control(m, design.nodes[node].at, role));
                }
                Ok(())
            };
            if let Some(enable) = m.read.enable.filter(|_| read == Action::Capture) {
                check(enable, "read enable")?;
            }
            if let Some(w) = m.write.as_ref().filter(|_| write == Action::Capture) {
                check(w.enable, "write enable")?;
                if !v(w.enable).is_zero() {
                    if let Some(mask) = w.mask {
                        check(mask, "write mask")?;
                        if v(mask).is_zero() {
                            continue;
                        }
                    }
                    check(w.address, "write address")?;
                    if m.read.mode == ReadMode::Disjoint
                        && read == Action::Capture
                        && !v(m.read.enable.expect("registered read")).is_zero()
                        && v(w.address).to_usize().is_some_and(|a| a < m.depth)
                    {
                        check(m.read.address, "disjoint read address")?;
                        if v(w.address) == v(m.read.address) {
                            return Err(collision(m, v(w.address).snapshot()));
                        }
                    }
                }
            }
        }
        let mut changed = false;
        for (i, (bank, m)) in self.memories.iter_mut().zip(&design.memories).enumerate() {
            let edges = action(i);
            if edges == (Action::Hold, Action::Hold) {
                continue;
            }
            let enable = m.read.enable.is_none_or(|a| !v(a).is_zero());
            let read = x(m.read.address)
                .is_none_or(Zero::is_zero)
                .then(|| v(m.read.address).to_usize().unwrap_or(usize::MAX));
            let active = m
                .write
                .as_ref()
                .filter(|w| edges.1 == Action::Capture && !v(w.enable).is_zero());
            let write = active.map(|w| Write {
                address: v(w.address).to_usize().unwrap_or(usize::MAX),
                data: v(w.data).clone(),
                mask: w.mask.map_or_else(|| bank.full.clone(), |id| v(id).clone()),
            });
            bank.edge_tracked(edges, read, enable, write, active.and_then(|w| x(w.data)))
                .map_err(|e| {
                    port_error(
                        m,
                        m.at,
                        "E_IR",
                        format!("invalid memory port {}: {e:?}", m.name),
                    )
                })?;
            changed = true;
        }
        Ok(changed)
    }
}
