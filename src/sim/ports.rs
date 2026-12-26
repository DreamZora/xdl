//! Connect the checked port nodes to the instance-local RAM/ROM banks.
//! All edge inputs address settled slots. No active edge reads a word or
//! register that has just been written by another port.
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
                    return Err(Error::new(signal.at, "E_UNINITIALIZED",
                        format!("unknown bits on output {}, use --events to observe uninitialized data", signal.name)));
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
                ReadMode::Old => Read::Old,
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

    // The action callback returns None for a held bank or Some(reset) on an edge.
    pub(super) fn commit_memories(
        &mut self,
        design: &Design,
        program: &Program,
        action: impl Fn(usize) -> Option<bool>,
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
            if self.unknown.is_empty() {
                break;
            }
            if action(i) != Some(false) {
                continue;
            }
            let check = |node: Id, role: &str| {
                if x(node).is_some_and(|bits| !bits.is_zero()) {
                    return Err(port_error(
                        m,
                        design.nodes[node].at,
                        "E_UNINITIALIZED",
                        format!("unknown {role} for memory {}", m.name),
                    ));
                }
                Ok(())
            };
            if let Some(enable) = m.read.enable {
                check(enable, "read enable")?;
            }
            if let Some(w) = &m.write {
                check(w.enable, "write enable")?;
                if !v(w.enable).is_zero() {
                    if let Some(mask) = w.mask {
                        check(mask, "write mask")?;
                        if v(mask).is_zero() {
                            continue;
                        }
                    }
                    check(w.address, "write address")?;
                }
            }
        }
        let mut changed = false;
        for (i, (bank, m)) in self.memories.iter_mut().zip(&design.memories).enumerate() {
            let Some(reset) = action(i) else { continue };
            let enable = m.read.enable.is_none_or(|a| !v(a).is_zero());
            let read = x(m.read.address)
                .is_none_or(Zero::is_zero)
                .then(|| v(m.read.address).to_usize().unwrap_or(usize::MAX));
            let active = m
                .write
                .as_ref()
                .filter(|w| !reset && !v(w.enable).is_zero());
            let write = active.map(|w| Write {
                address: v(w.address).to_usize().unwrap_or(usize::MAX),
                data: v(w.data).clone(),
                mask: w.mask.map_or_else(|| bank.full.clone(), |id| v(id).clone()),
            });
            bank.edge_tracked(reset, read, enable, write, active.and_then(|w| x(w.data)))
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
