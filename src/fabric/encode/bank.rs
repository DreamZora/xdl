//! One transfer contains an ordered list of physical frames. Region changes
//! and the end of the transfer are the only places to insert pad frames.
use super::{Config, Order};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::ops::Range;

mod checks;
mod words;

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
    #[serde(skip_serializing_if = "Option::is_none")]
    record_checks: Option<checks::RecordChecks>,
    #[serde(skip_serializing_if = "Option::is_none")]
    tagged_words: Option<words::TaggedWords>,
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

struct Geometry {
    data_bits: usize,
    prefix: usize,
    suffix: usize,
    record_bytes: usize,
    pad_bits: usize,
    burst_bytes: usize,
}

impl Geometry {
    fn check(&self, config: &mut Config, start: usize) -> Result<(), String> {
        config.cover(start, self.data_bits, true)?;
        config.charge(self.record_bytes * 8 - self.data_bits)
    }
}

impl Bank {
    pub(in crate::fabric) fn data_bits(&self) -> Result<usize, String> {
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
        let width = match &self.ecc {
            Some(ecc) => ecc.width(bits)?,
            None => 0,
        };
        Ok(bits - width)
    }

    fn geometry(&self) -> Result<Geometry, String> {
        let data_bits = self.data_bits()?;
        let pad = self
            .padding
            .checked_mul(self.frame_bytes * 8)
            .ok_or("padding size overflow")?;
        let mut header = 0;
        for field in &self.fields {
            if field.bytes == 0 || field.bytes > 256 - header {
                return Err("expected nonempty fields and at most 256 header bytes".into());
            }
            header += field.bytes;
        }
        let (prefix, suffix) = self
            .record_checks
            .as_ref()
            .map_or(Ok((0, 0)), |envelope| envelope.geometry(self))?;
        let burst_bytes = self
            .tagged_words
            .as_ref()
            .map_or(Ok(0), |tag| tag.geometry(self))?;
        let record_bytes = header + prefix + self.frame_bytes + suffix;
        if record_bytes > usize::MAX / 8 {
            return Err("record size overflow".into());
        }
        Ok(Geometry {
            data_bits,
            prefix: header + prefix,
            suffix,
            record_bytes,
            pad_bits: pad,
            burst_bytes,
        })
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
        let shape = self.geometry()?;
        if self.tagged_words.is_some() {
            *input = input
                .get(shape.burst_bytes - 8..)
                .ok_or("truncated word header")?;
        }
        for (i, record) in self.records.iter().enumerate() {
            let start = record.source;
            let record = input
                .get(..shape.record_bytes)
                .ok_or_else(|| format!("truncated bank record {i}"))?;
            let frame = &record[shape.prefix..shape.record_bytes - shape.suffix];
            let gap = self.ecc.as_ref().map_or(shape.data_bits, |ecc| ecc.at);
            let width = self.frame_bytes * 8 - shape.data_bits;
            for data in 0..shape.data_bits {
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
            *input = &input[shape.record_bytes..];
            if self.ends_region(i) {
                *input = input
                    .get(shape.pad_bits / 8..)
                    .ok_or("truncated region padding")?;
            }
        }
        if self.tagged_words.is_some() {
            *input = input.get(8..).ok_or("truncated burst check")?;
        }
        Ok(())
    }

    pub(super) fn validate_read(&self, config: &mut Config) -> Result<usize, String> {
        let shape = self.geometry()?;
        let mut total = shape.burst_bytes;
        config.charge(total * 8)?;
        for (i, record) in self.records.iter().enumerate() {
            shape.check(config, record.source)?;
            total += shape.record_bytes;
            if self.ends_region(i) {
                config.charge(shape.pad_bits)?;
                total += shape.pad_bits / 8;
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
        let shape = self.geometry()?;
        config.charge(shape.burst_bytes * 8)?;
        if let Some(tag) = &self.tagged_words {
            tag.start(self.endian, out);
        }
        let payload = out.len();
        let mut seen = HashSet::new();
        for (i, record) in self.records.iter().enumerate() {
            if !seen.insert((record.region, record.address)) {
                return Err(format!(
                    "duplicate frame address {} in region {}",
                    record.address, record.region
                ));
            }
            shape
                .check(config, record.source)
                .map_err(|e| format!("record {i}: {e}"))?;
            let source = record.source..record.source + shape.data_bits;
            if !reuse(config, source, shape.record_bytes, out) {
                let mark = out.len();
                if let Some(checks) = &self.record_checks {
                    checks.start(i, self.records.len(), out);
                }
                for field in &self.fields {
                    field
                        .append(self, record, out)
                        .map_err(|e| format!("record {i}: {e}"))?;
                }
                let start = out.len();
                if let Some(ecc) = &self.ecc {
                    out.resize(start + self.frame_bytes, 0);
                    ecc.fill(
                        config,
                        record.source,
                        self.frame_bytes * 8 - shape.data_bits,
                        &mut out[start..],
                    );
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
                if let Some(checks) = &self.record_checks {
                    checks.finish(mark, record.address, self, out);
                }
            }
            if self.ends_region(i) {
                config.charge(shape.pad_bits)?;
                out.resize(out.len() + shape.pad_bits / 8, 0);
            }
        }
        if let Some(tag) = &self.tagged_words {
            tag.finish(self.endian, payload, out)?;
        }
        Ok(())
    }
}
