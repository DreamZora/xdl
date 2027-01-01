//! Address i is bit (i % 8) of byte (i / 8), irrespective of transport order.
use super::Packed;
use std::{ops::Range, sync::Arc};

pub(super) struct Config {
    pub(super) bits: Arc<Packed>,
    source: Vec<u8>,
    sent: Vec<u8>,
    remaining: usize,
}

fn masks(range: Range<usize>) -> (Range<usize>, u8, u8) {
    let bytes = range.start / 8..range.end.div_ceil(8);
    let left = u8::MAX << (range.start % 8);
    let right = u8::MAX >> (7 - (range.end - 1) % 8);
    (bytes, left, right)
}

fn mark(bitmap: &mut [u8], range: Range<usize>) {
    let (bytes, left, right) = masks(range);
    let row = &mut bitmap[bytes];
    let last = row.len() - 1;
    if last == 0 {
        row[0] |= left & right;
    } else {
        row[0] |= left;
        row[1..last].fill(u8::MAX);
        row[last] |= right;
    }
}

impl Config {
    pub fn new(input: &[u8]) -> Result<Self, String> {
        let mut bits = Vec::with_capacity(input.len().div_ceil(8));
        let (blocks, tail) = input.as_chunks::<8>();
        for block in blocks {
            let word = u64::from_le_bytes(*block);
            let bad = word & !0x0101_0101_0101_0101;
            if bad != 0 {
                let at = bits.len() * 8 + bad.trailing_zeros() as usize / 8;
                return Err(format!("non-binary configuration bit at {at}"));
            }
            // Disjoint partial products gather the eight low bits in byte 7.
            bits.push((word.wrapping_mul(0x0102_0408_1020_4080) >> 56) as u8);
        }
        if !tail.is_empty() {
            let mut last = 0;
            for (i, &bit) in tail.iter().enumerate() {
                if bit > 1 {
                    let at = bits.len() * 8 + i;
                    return Err(format!("non-binary configuration bit at {at}"));
                }
                last |= bit << i;
            }
            bits.push(last);
        }
        Ok(Self::from_packed(Arc::new(Packed::from_bytes(
            input.len(),
            bits,
        ))))
    }

    pub(super) fn from_packed(bits: Arc<Packed>) -> Self {
        let len = bits.len();
        Self {
            source: vec![0; bits.bytes().len()],
            sent: vec![0; bits.bytes().len()],
            bits,
            remaining: len.saturating_mul(64).max(65_536),
        }
    }

    pub fn charge(&mut self, size: usize) -> Result<(), String> {
        self.remaining = self
            .remaining
            .checked_sub(size)
            .ok_or("configuration scan budget exceeded")?;
        Ok(())
    }

    fn select(&mut self, start: usize, size: usize) -> Result<Range<usize>, String> {
        let end = start
            .checked_add(size)
            .filter(|&end| end <= self.bits.len() && end > start)
            .ok_or_else(|| format!("invalid configuration range: {size} bits at {start}"))?;
        self.charge(size)?;
        Ok(start..end)
    }

    pub fn any(&mut self, start: usize, size: usize) -> Result<bool, String> {
        let (bytes, left, right) = masks(self.select(start, size)?);
        let row = &self.bits.bytes()[bytes];
        let last = row.len() - 1;
        if last == 0 {
            Ok(row[0] & left & right != 0)
        } else {
            Ok(
                row[0] & left != 0
                    || row[last] & right != 0
                    || row[1..last].iter().any(|&b| b != 0),
            )
        }
    }

    pub fn cover(&mut self, start: usize, size: usize, sent: bool) -> Result<(), String> {
        let range = self.select(start, size)?;
        mark(&mut self.source, range.clone());
        if sent {
            mark(&mut self.sent, range);
        }
        Ok(())
    }

    // The caller has already checked that all of these bytes are in bounds.
    pub fn append(&self, start: usize, size: usize, out: &mut Vec<u8>) {
        let source = &self.bits.bytes()[start / 8..];
        let shift = start % 8;
        if shift == 0 {
            out.extend_from_slice(&source[..size]);
        } else {
            out.extend(
                source[..=size]
                    .windows(2)
                    .map(|w| (w[0] >> shift) | (w[1] << (8 - shift))),
            );
        }
    }

    // Enumerate set bits of a checked slice in ascending local coordinates.
    pub fn for_ones(&self, start: usize, size: usize, mut visit: impl FnMut(usize)) {
        let (bytes, left, right) = masks(start..start + size);
        let row = &self.bits.bytes()[bytes];
        for (i, &byte) in row.iter().enumerate() {
            let mut ones = byte;
            if i == 0 {
                ones &= left;
            }
            if i + 1 == row.len() {
                ones &= right;
            }
            while ones != 0 {
                visit(i * 8 + ones.trailing_zeros() as usize - start % 8);
                ones &= ones - 1;
            }
        }
    }

    // Compare only the requested physical bits. Adjacent records can share
    // both boundary bytes without depending on any of the same bits.
    pub fn unchanged(&self, prior: &[u8], range: Range<usize>) -> bool {
        let (bytes, left, right) = masks(range);
        let old = &prior[bytes.clone()];
        let new = &self.bits.bytes()[bytes];
        let last = old.len() - 1;
        if last == 0 {
            (old[0] ^ new[0]) & left & right == 0
        } else {
            (old[0] ^ new[0]) & left == 0
                && (old[last] ^ new[last]) & right == 0
                && old[1..last] == new[1..last]
        }
    }

    pub fn verify(&self) -> Result<bool, String> {
        let mut active = false;
        for (i, &source) in self.source.iter().enumerate() {
            let valid = u8::MAX >> 8usize.saturating_sub(self.bits.len() - i * 8);
            let missing = !source & valid;
            let omitted = self.bits.bytes()[i] & !self.sent[i];
            let bad = missing | omitted;
            if bad != 0 {
                let offset = bad.trailing_zeros() as usize;
                let at = i * 8 + offset;
                if missing & (1 << offset) != 0 {
                    return Err(format!("unreferenced configuration bit at {at}"));
                }
                return Err(format!("omitted nonzero source bit at {at}"));
            }
            active |= self.sent[i] != 0;
        }
        Ok(active)
    }
}
