//! One instance's 1R1W storage. Callers decide when an active
//! edge occurs and supply sampled addresses and controls. No global image cache.
use super::events::Action;
use super::word::Word;
use std::ops::{BitAnd, BitOr, BitXor};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Read {
    /// Registered output, before the masked write.
    Old,
    /// Registered output, after the masked write.
    New,
    /// Asynchronous port, addressed again on every observation.
    Now,
}

/// Unknown positions have a canonical zero in `value`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(C)]
pub struct Bits<T> {
    pub value: T,
    pub known: T,
}

#[derive(Debug, Clone, Copy)]
pub struct Write<T> {
    pub address: usize,
    pub data: T,
    pub mask: T,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MemoryError {
    Width,
    Depth,
    Capacity,
    ImageLength,
    ImageWord(usize),
    ReadOnly,
    CombinationalEnable,
    WriteWidth,
}

#[derive(Debug)]
pub struct Memory<T> {
    words: Vec<Bits<T>>,
    pub(super) full: T,
    mode: Read,
    read_only: bool,
    q: Bits<T>,
}

impl<T: Word> Memory<T> {
    pub(super) const BYTE_LIMIT: usize = 64 << 20;

    pub(super) fn word_bytes(width: usize) -> usize {
        std::mem::size_of::<Bits<T>>().max(2 * width.div_ceil(8))
    }

    /// A missing RAM image leaves every bit unknown. Images must be complete.
    pub fn ram(
        width: usize,
        depth: usize,
        mode: Read,
        initial: Option<&[T]>,
    ) -> Result<Self, MemoryError> {
        Self::new(width, depth, mode, initial, false)
    }

    pub fn rom(width: usize, depth: usize, mode: Read, initial: &[T]) -> Result<Self, MemoryError> {
        Self::new(width, depth, mode, Some(initial), true)
    }

    fn new(
        width: usize,
        depth: usize,
        mode: Read,
        initial: Option<&[T]>,
        read_only: bool,
    ) -> Result<Self, MemoryError> {
        if width == 0 || width > T::MAX_BITS {
            return Err(MemoryError::Width);
        }
        if depth == 0 {
            return Err(MemoryError::Depth);
        }
        // Limit both the vector of slots and the two bit planes before allocating.
        // This is an execution bound per bank, not a source-level restriction.
        if depth > Self::BYTE_LIMIT / Self::word_bytes(width) {
            return Err(MemoryError::Capacity);
        }
        let full = T::mask(width);
        if let Some(values) = initial {
            if values.len() != depth {
                return Err(MemoryError::ImageLength);
            }
            if let Some(index) = values.iter().position(|v| v > &full) {
                return Err(MemoryError::ImageWord(index));
            }
        }
        let q = Bits {
            value: T::zero(),
            known: T::zero(),
        };
        let mut words = Vec::new();
        words
            .try_reserve_exact(depth)
            .map_err(|_| MemoryError::Capacity)?;
        if let Some(values) = initial {
            words.extend(values.iter().map(|v| Bits {
                value: v.clone(),
                known: full.clone(),
            }));
        } else {
            words.resize(depth, q.clone());
        }
        Ok(Self {
            words,
            full,
            mode,
            read_only,
            q,
        })
    }

    fn zero(&self) -> Bits<T> {
        Bits {
            value: T::zero(),
            known: self.full.clone(),
        }
    }

    fn read(&self, address: usize) -> Bits<T> {
        self.words
            .get(address)
            .cloned()
            .unwrap_or_else(|| self.zero())
    }

    fn sample(&self, address: Option<usize>) -> Bits<T> {
        address.map_or_else(
            || Bits {
                value: T::zero(),
                known: T::zero(),
            },
            |a| self.read(a),
        )
    }

    // A missing word denotes a known out-of-range zero. Borrow both
    // planes so the evaluator can consume either without copying the other.
    pub(super) fn observed(&self, address: usize) -> Option<&Bits<T>> {
        if self.mode == Read::Now {
            self.words.get(address)
        } else {
            Some(&self.q)
        }
    }

    /// Native settling borrows either the addressed bank or the single
    /// registered output. Neither may be updated during this observation.
    #[cfg(feature = "llvm-orc")]
    pub(super) fn read_slice(&self) -> &[Bits<T>] {
        if self.mode == Read::Now {
            &self.words
        } else {
            std::slice::from_ref(&self.q)
        }
    }

    pub fn output(&self, address: usize) -> Bits<T> {
        self.observed(address)
            .cloned()
            .unwrap_or_else(|| self.zero())
    }

    /// Apply one active edge atomically. Validate before updating any word or
    /// read register. A disabled write is None. A Now port has no enable.
    pub fn edge(
        &mut self,
        reset: bool,
        read_addr: usize,
        enable: bool,
        write: Option<Write<T>>,
    ) -> Result<(), MemoryError>
    where
        for<'b> &'b T: BitAnd<Output = T> + BitOr<Output = T> + BitXor<Output = T>,
        T: BitOr<Output = T>,
    {
        let action = if reset {
            Action::Reset
        } else {
            Action::Capture
        };
        self.edge_tracked((action, action), Some(read_addr), enable, write, None)
    }

    // Inputs to the public standalone port are fully known. The interpreter
    // also needs to store unknown data bits and sample unknown read addresses.
    pub(super) fn edge_tracked(
        &mut self,
        (read_edge, write_edge): (Action, Action),
        read_addr: Option<usize>,
        enable: bool,
        write: Option<Write<T>>,
        data_unknown: Option<&T>,
    ) -> Result<(), MemoryError>
    where
        for<'b> &'b T: BitAnd<Output = T> + BitOr<Output = T> + BitXor<Output = T>,
        T: BitOr<Output = T>,
    {
        if self.mode == Read::Now && !enable {
            return Err(MemoryError::CombinationalEnable);
        }
        if let Some(w) = &write {
            if self.read_only {
                return Err(MemoryError::ReadOnly);
            }
            if w.mask > self.full || w.data > self.full {
                return Err(MemoryError::WriteWidth);
            }
        }
        if read_edge == Action::Reset && self.mode != Read::Now {
            self.q = self.zero();
        }
        let sample = read_edge == Action::Capture && enable;
        if self.mode == Read::Old && sample {
            self.q = self.sample(read_addr);
        }
        if let Some(w) = write.filter(|_| write_edge == Action::Capture) {
            if let Some(cell) = self.words.get_mut(w.address) {
                let keep = &self.full ^ &w.mask;
                let known = match data_unknown {
                    Some(unknown) if !unknown.is_zero() => &w.mask & &(&self.full ^ unknown),
                    _ => w.mask,
                };
                cell.value = (&cell.value & &keep) | (&w.data & &known);
                cell.known = (&cell.known & &keep) | known;
            }
        }
        if self.mode == Read::New && sample {
            self.q = self.sample(read_addr);
        }
        Ok(())
    }
}
