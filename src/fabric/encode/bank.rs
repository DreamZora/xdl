//! One transfer contains an ordered list of physical frames. Region changes
//! and the end of the transfer are the only places to insert pad frames.
use super::{Config, Order};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::ops::Range;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bank {
    frame_bytes: usize,
    word_bytes: usize,
    endian: Endian,
    padding: usize,
    #[serde(default)]
    fields: Vec<Field>,
    pub(in crate::fabric) records: Vec<Record>,
    ecc: Option<Ecc>,
}

#[derive(Debug, Clone, PartialEq, Eq, Copy, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Endian {
    Big,
    Little,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(in crate::fabric) struct Record {
    region: u32,
    pub(in crate::fabric) address: u32,
    pub(in crate::fabric) source: usize,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Field {
    field: Value,
    bytes: usize,
    endian: Endian,
}

#[derive(Debug, Clone, PartialEq, Eq, Copy, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Value {
    Region,
    Address,
    Length,
    Words,
}

impl Field {
    fn append(&self, bank: &Bank, record: &Record, out: &mut Vec<u8>) -> Result<(), String> {
        let mut value = match self.field {
            Value::Region => record.region as u64,
            Value::Address => record.address as u64,
            Value::Length => bank.frame_bytes as u64,
            Value::Words => (bank.frame_bytes / bank.word_bytes) as u64,
        };
        let start = out.len();
        for _ in 0..self.bytes {
            out.push(value as u8);
            value >>= 8;
        }
        if value != 0 {
            return Err(format!(
                "{:?} does not fit {} bytes",
                self.field, self.bytes
            ));
        }
        if matches!(self.endian, Endian::Big) {
            out[start..].reverse();
        }
        Ok(())
    }
}

/// Extended Hamming code. Supply parity-check column labels in physical
/// bit order, including the gap where the check bits themselves will go.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Ecc {
    at: usize,
    runs: Vec<Run>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Run {
    bits: u32,
    column: u32,
}

impl Ecc {
    fn width(&self, frame_bits: usize) -> Result<usize, String> {
        let mut last = 0;
        let mut count = 0usize;
        for run in &self.runs {
            // Column 0 and powers of two belong to parity bits. Consecutive
            // labels in one run cannot cross a power of two.
            let end = run
                .bits
                .checked_sub(1)
                .and_then(|n| run.column.checked_add(n))
                .ok_or("empty or overflowing ECC run")?;
            if run.column <= last
                || run.column.is_power_of_two()
                || end.leading_zeros() != run.column.leading_zeros()
            {
                return Err(format!(
                    "reserved or repeated ECC column in run at {}",
                    run.column
                ));
            }
            count = count
                .checked_add(run.bits as usize)
                .ok_or("ECC size overflow")?;
            last = end;
        }
        if count != frame_bits {
            return Err(format!("ECC covers {count} bits, expected {frame_bits}"));
        }
        let width = (u32::BITS - last.leading_zeros()) as usize + 1;
        if width >= frame_bits || self.at > frame_bits - width {
            return Err("ECC field outside frame or no data bits".into());
        }
        Ok(width)
    }

    fn fill(&self, config: &Config, start: usize, width: usize, frame: &mut [u8]) {
        let data = frame.len() * 8 - width;
        let mut run = 0;
        let mut base = 0;
        let mut syndrome = 0u32;
        let mut parity = false;
        config.for_ones(start, data, |bit| {
            let pos = if bit < self.at { bit } else { bit + width };
            frame[pos / 8] |= 1 << (pos % 8);
            while pos - base >= self.runs[run].bits as usize {
                base += self.runs[run].bits as usize;
                run += 1;
            }
            syndrome ^= self.runs[run].column + (pos - base) as u32;
            parity = !parity;
        });
        parity ^= syndrome.count_ones() % 2 == 1;
        let code = u64::from(syndrome) | (u64::from(parity) << (width - 1));
        for i in 0..width {
            let pos = self.at + i;
            frame[pos / 8] |= (((code >> i) & 1) as u8) << (pos % 8);
        }
    }
}

impl Bank {
    pub(in crate::fabric) fn data_bits(&self) -> Result<usize, String> {
        let (size, _, width, _) = self.geometry()?;
        Ok(size - width)
    }

    fn geometry(&self) -> Result<(usize, usize, usize, usize), String> {
        if self.records.is_empty()
            || self.frame_bytes == 0
            || self.word_bytes == 0
            || !self.frame_bytes.is_multiple_of(self.word_bytes)
        {
            return Err("expected nonempty bank and whole words in each frame".into());
        }
        let bits = self
            .frame_bytes
            .checked_mul(8)
            .ok_or("frame size overflow")?;
        let pad = self
            .padding
            .checked_mul(bits)
            .ok_or("padding size overflow")?;
        let width = match &self.ecc {
            Some(ecc) => ecc.width(bits)?,
            None => 0,
        };
        let mut header = 0;
        for field in &self.fields {
            if field.bytes == 0 || field.bytes > 256 - header {
                return Err("expected nonempty fields and at most 256 header bytes".into());
            }
            header += field.bytes;
        }
        Ok((bits, pad, width, header))
    }

    fn ends_region(&self, index: usize) -> bool {
        self.records
            .get(index + 1)
            .is_none_or(|next| next.region != self.records[index].region)
    }

    // Consume only configuration bits. Header fields, ECC and region padding
    // are derived; the final canonical comparison checks all three.
    pub(super) fn read(
        &self,
        input: &mut &[u8],
        order: Order,
        bits: &mut super::decode::Readback,
    ) -> Result<(), String> {
        let (size, pad, width, header) = self.geometry()?;
        for (i, record) in self.records.iter().enumerate() {
            let start = record.source;
            let frame = input
                .get(header..)
                .and_then(|s| s.get(..self.frame_bytes))
                .ok_or_else(|| format!("truncated bank record {i}"))?;
            let gap = self.ecc.as_ref().map_or(size, |ecc| ecc.at);
            for data in 0..size - width {
                let physical = if data < gap { data } else { data + width };
                let index = physical / 8;
                let byte = match self.endian {
                    Endian::Little => index,
                    Endian::Big => {
                        let offset = index % self.word_bytes;
                        index - offset + (self.word_bytes - 1 - offset)
                    }
                };
                bits.write(start + data, order, frame[byte], physical % 8)?;
            }
            *input = &input[header + self.frame_bytes..];
            if self.ends_region(i) {
                *input = input.get(pad / 8..).ok_or("truncated region padding")?;
            }
        }
        Ok(())
    }

    pub(super) fn validate_read(&self, config: &mut Config) -> Result<usize, String> {
        let (size, pad, width, header) = self.geometry()?;
        let mut total = 0usize;
        for (i, record) in self.records.iter().enumerate() {
            config.cover(record.source, size - width, true)?;
            config.charge(header * 8 + width)?;
            total += header + self.frame_bytes;
            if self.ends_region(i) {
                config.charge(pad)?;
                total += pad / 8;
            }
        }
        Ok(total)
    }

    pub(super) fn append(
        &self,
        config: &mut Config,
        order: Order,
        out: &mut Vec<u8>,
        mut reuse: impl FnMut(&Config, Range<usize>, usize, &mut Vec<u8>) -> bool,
    ) -> Result<(), String> {
        let (bits, pad, width, header) = self.geometry()?;
        let mut seen = HashSet::new();
        for (i, record) in self.records.iter().enumerate() {
            if !seen.insert((record.region, record.address)) {
                return Err(format!(
                    "duplicate frame address {} in region {}",
                    record.address, record.region
                ));
            }
            config
                .cover(record.source, bits - width, true)
                .map_err(|e| format!("record {i}: {e}"))?;
            config.charge(header * 8 + width)?;
            for field in &self.fields {
                field
                    .append(self, record, out)
                    .map_err(|e| format!("record {i}: {e}"))?;
            }
            let source = record.source..record.source + (bits - width);
            if !reuse(config, source, self.frame_bytes, out) {
                let start = out.len();
                if let Some(ecc) = &self.ecc {
                    out.resize(start + self.frame_bytes, 0);
                    ecc.fill(config, record.source, width, &mut out[start..]);
                } else {
                    config.append(record.source, self.frame_bytes, out);
                }
                if matches!(order, Order::Msb) {
                    for byte in &mut out[start..] {
                        *byte = byte.reverse_bits();
                    }
                }
                if matches!(self.endian, Endian::Big) {
                    for word in out[start..].chunks_exact_mut(self.word_bytes) {
                        word.reverse();
                    }
                }
            }
            if self.ends_region(i) {
                config.charge(pad)?;
                out.resize(out.len() + pad / 8, 0);
            }
        }
        Ok(())
    }
}
