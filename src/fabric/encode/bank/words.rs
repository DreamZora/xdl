//! Framing for a burst of tagged register writes. Commands are data from
//! the package; the tag is extracted from each command exactly once.
use super::{Bank, Endian};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct TaggedWords {
    tag_shift: u8,
    tag_bits: u8,
    setup: Vec<Write>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    idle: Vec<u32>,
    port: u32,
    count_prefix: u32,
    count_bits: u8,
    crc32c_header: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Write {
    command: u32,
    value: u32,
}

impl Endian {
    pub(super) fn put(self, word: u32, dest: &mut Vec<u8>) {
        dest.extend_from_slice(&match self {
            Self::Little => word.to_le_bytes(),
            Self::Big => word.to_be_bytes(),
        });
    }

    pub(super) fn get(self, bytes: [u8; 4]) -> u32 {
        match self {
            Self::Little => u32::from_le_bytes(bytes),
            Self::Big => u32::from_be_bytes(bytes),
        }
    }
}

const REFLECTED: u32 = 0x82f6_3b78;

const fn shift_bit(word: u32) -> u32 {
    (word >> 1) ^ (0u32.wrapping_sub(word & 1) & REFLECTED)
}

static CRC32C: [u32; 256] = {
    let mut table = [0; 256];
    let mut i = 0;
    while i < table.len() {
        let mut entry = i as u32;
        let mut bit = 0;
        while bit < 8 {
            entry = shift_bit(entry);
            bit += 1;
        }
        table[i] = entry;
        i += 1;
    }
    table
};

impl TaggedWords {
    pub(super) fn geometry(&self, bank: &Bank) -> Result<usize, String> {
        if bank.word_bytes != 4 || !bank.fields.is_empty() || bank.record_checks.is_some() {
            return Err(
                "tagged_words requires plain 32-bit records, without per-record fields or checks"
                    .into(),
            );
        }
        if self.tag_bits == 0 || u16::from(self.tag_bits) + u16::from(self.tag_shift) > 32 {
            return Err("tagged_words: tag must fit in its command word".into());
        }
        if !(1..=32).contains(&self.count_bits) || self.count_prefix & self.mask() != 0 {
            return Err("tagged_words: invalid or overlapping count bits".into());
        }
        let framing = self.setup.len() * 8 + self.idle.len() * 4 + 16;
        if framing > 256 {
            return Err("tagged_words: more than 256 bytes of framing".into());
        }
        Ok(framing)
    }

    fn mask(&self) -> u32 {
        u32::MAX >> (32 - self.count_bits)
    }

    // The checksum sees the numeric word LSB first and then just the
    // selected tag bits. No command words are part of the checksum data.
    fn update(&self, crc: u32, command: u32, value: u32) -> u32 {
        let mut state = crc ^ value;
        for _ in 0..4 {
            state = (state >> 8) ^ CRC32C[state as u8 as usize];
        }
        let mut tag = command >> self.tag_shift;
        for _ in 0..self.tag_bits {
            state = shift_bit(state ^ (tag & 1));
            tag >>= 1;
        }
        state
    }

    pub(super) fn start(&self, endian: Endian, out: &mut Vec<u8>) {
        for write in &self.setup {
            endian.put(write.command, out);
            endian.put(write.value, out);
        }
        for &word in &self.idle {
            endian.put(word, out);
        }
        endian.put(self.port, out);
        endian.put(self.count_prefix, out);
    }

    pub(super) fn finish(
        &self,
        endian: Endian,
        start: usize,
        out: &mut Vec<u8>,
    ) -> Result<(), String> {
        let data = &out[start..];
        let count = data.len() / 4;
        if count > self.mask() as usize {
            return Err(format!(
                "tagged_words: {count} words do not fit in {} count bits",
                self.count_bits
            ));
        }
        let mut crc = 0;
        for write in &self.setup {
            crc = self.update(crc, write.command, write.value);
        }
        for word in data.as_chunks::<4>().0 {
            crc = self.update(crc, self.port, endian.get(*word));
        }
        let header = self.count_prefix | count as u32;
        out[start - 4..start].copy_from_slice(&match endian {
            Endian::Little => header.to_le_bytes(),
            Endian::Big => header.to_be_bytes(),
        });
        endian.put(self.crc32c_header, out);
        endian.put(crc, out);
        Ok(())
    }
}
