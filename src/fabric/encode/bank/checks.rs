//! A fixed record envelope with independent data-plane and wire checks.
//! Address intervals suppress only the inner code, not the data or its slot.
use super::{Bank, Endian};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct RecordChecks {
    prefix_bytes: usize,
    #[serde(default)]
    first: Vec<u8>,
    #[serde(default)]
    last: Vec<u8>,
    plane_crc32: Option<Plane>,
    #[serde(default)]
    gap_bytes: usize,
    #[serde(default)]
    crc16_modbus: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Plane {
    polynomial: u32,
    initial: u32,
    #[serde(default)]
    zero_ranges: Vec<[u32; 2]>,
}

impl Plane {
    fn compute(&self, address: u32, bytes: &[u8], endian: Endian) -> u32 {
        let idx = self
            .zero_ranges
            .partition_point(|&[_, last]| last < address);
        if self
            .zero_ranges
            .get(idx)
            .is_some_and(|&[first, _]| first <= address)
        {
            return 0;
        }
        let mut crc = self.initial;
        let words = bytes.as_chunks::<4>().0;
        for lane in (0..32).rev() {
            for &word in words {
                let input = (endian.get(word) >> lane) & 1;
                let feedback = input ^ (crc >> 31);
                crc = (crc << 1) ^ (self.polynomial & 0u32.wrapping_sub(feedback));
            }
        }
        crc
    }
}

static MODBUS: [u16; 256] = {
    let mut table = [0; 256];
    let mut i = 0;
    while i < table.len() {
        let mut value = i as u16;
        let mut n = 0;
        while n < 8 {
            value = (value >> 1) ^ (0xa001 & 0u16.wrapping_sub(value & 1));
            n += 1;
        }
        table[i] = value;
        i += 1;
    }
    table
};

impl RecordChecks {
    pub(super) fn geometry(&self, bank: &Bank) -> Result<(usize, usize), String> {
        if self.prefix_bytes > 256
            || self.gap_bytes > 256
            || self.first.len().max(self.last.len()) > self.prefix_bytes
        {
            return Err("record_checks: invalid prefix or gap length".into());
        }
        if bank.records.len() == 1
            && !self.first.is_empty()
            && !self.last.is_empty()
            && self.first != self.last
        {
            return Err("record_checks: a single record cannot have conflicting markers".into());
        }
        let mut tail = self.gap_bytes + 2 * usize::from(self.crc16_modbus);
        if let Some(plane) = &self.plane_crc32 {
            if bank.word_bytes != 4 || plane.polynomial & 1 == 0 {
                return Err("plane_crc32 needs 32-bit words and an odd polynomial".into());
            }
            let mut previous = None;
            for &[first, last] in &plane.zero_ranges {
                if first > last || previous.is_some_and(|p| first <= p) {
                    return Err(
                        "plane_crc32: expected sorted disjoint inclusive zero_ranges".into(),
                    );
                }
                previous = Some(last);
            }
            tail += 4;
        }
        Ok((self.prefix_bytes, tail))
    }

    pub(super) fn start(&self, index: usize, count: usize, bytes: &mut Vec<u8>) {
        let mark = if index == 0 && !self.first.is_empty() {
            self.first.as_slice()
        } else if index + 1 == count {
            self.last.as_slice()
        } else {
            &[]
        };
        let end = bytes.len() + self.prefix_bytes;
        bytes.extend_from_slice(mark);
        bytes.resize(end, 0);
    }

    pub(super) fn finish(&self, start: usize, address: u32, bank: &Bank, bytes: &mut Vec<u8>) {
        if let Some(plane) = &self.plane_crc32 {
            let crc = plane.compute(
                address,
                &bytes[bytes.len() - bank.frame_bytes..],
                bank.endian,
            );
            bank.endian.put(crc, bytes);
        }
        bytes.resize(bytes.len() + self.gap_bytes, 0);
        if self.crc16_modbus {
            let mut crc = u16::MAX;
            for &byte in &bytes[start..] {
                crc = (crc >> 8) ^ MODBUS[(crc as u8 ^ byte) as usize];
            }
            bytes.extend_from_slice(&crc.to_le_bytes());
        }
    }
}
