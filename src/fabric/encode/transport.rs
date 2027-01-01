//! Outer fields are never fed into the local CRC. Reserve their space in
//! the final image, then fill it from the bytes actually sent (including hits).
use super::{Recipe, Stream};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(
    untagged,
    deny_unknown_fields,
    expecting = "one header field: text or crc32_mpeg2 (blocks or transfer)"
)]
pub enum Header {
    Text { text: String },
    Check { crc32_mpeg2: Scope },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Scope {
    /// Concatenated packets without any outer lengths.
    Blocks,
    /// The entire body, including the outer lengths.
    Transfer,
}

const fn mpeg_table() -> [u32; 256] {
    let mut table = [0; 256];
    let mut i = 0;
    while i < 256 {
        let mut word = (i as u32) << 24;
        let mut n = 0;
        while n < 8 {
            word = (word << 1)
                ^ if word & 0x8000_0000 != 0 {
                    0x04c1_1db7
                } else {
                    0
                };
            n += 1;
        }
        table[i] = word;
        i += 1;
    }
    table
}

fn mpeg2(mut state: u32, bytes: &[u8]) -> u32 {
    static TABLE: [u32; 256] = mpeg_table();
    for &byte in bytes {
        let index = (state >> 24) as u8 ^ byte;
        state = (state << 8) ^ TABLE[index as usize];
    }
    state
}

impl Stream {
    pub(super) fn new(recipe: &Recipe) -> Result<Self, String> {
        let block_length = match recipe.block_length {
            None => 0,
            Some(width @ 1..=8) => usize::from(width),
            _ => return Err("block_length must occupy 1 to 8 bytes".into()),
        };
        let mut header_len = 0;
        let mut blocks_crc = None;
        for item in &recipe.header {
            header_len += match item {
                Header::Text { text } => {
                    if text.is_empty()
                        || !text
                            .bytes()
                            .all(|byte| matches!(byte, b' '..=b'~' | b'\n' | b'\t' | b'\r'))
                    {
                        return Err("expected nonempty ASCII header text".into());
                    }
                    text.len()
                }
                Header::Check { crc32_mpeg2 } => {
                    if *crc32_mpeg2 == Scope::Blocks {
                        blocks_crc = Some(u32::MAX);
                    }
                    32
                }
            };
            if header_len > 4096 {
                return Err("transport header exceeds 4096 bytes".into());
            }
        }
        Ok(Self {
            bytes: vec![0; header_len],
            crc: recipe.crc,
            register: recipe.crc.initial(),
            block_length,
            header_len,
            overhead: header_len,
            blocks_crc,
        })
    }

    pub(super) fn begin_block(&mut self) -> usize {
        let start = self.bytes.len();
        if self.block_length != 0 {
            self.bytes.extend_from_slice(&[0; 8][..self.block_length]);
            self.overhead += self.block_length;
        }
        start
    }

    pub(super) fn end_block(&mut self, start: usize) -> Result<(), String> {
        if self.block_length == 0 && self.blocks_crc.is_none() {
            return Ok(());
        }
        let (length, packet) = self.bytes[start..].split_at_mut(self.block_length);
        if !length.is_empty() {
            let bits = (packet.len() as u64)
                .checked_mul(8)
                .ok_or("block bit count overflow")?;
            let word = bits.to_be_bytes();
            let (high, low) = word.split_at(word.len() - length.len());
            if high.iter().any(|&byte| byte != 0) {
                return Err(format!(
                    "cannot encode {bits} bits with a {}-byte block_length",
                    length.len()
                ));
            }
            length.copy_from_slice(low);
        }
        if let Some(state) = &mut self.blocks_crc {
            *state = mpeg2(*state, packet);
        }
        Ok(())
    }

    pub(super) fn finish(mut self, fields: &[Header]) -> Vec<u8> {
        let (header, body) = self.bytes.split_at_mut(self.header_len);
        let mut offset = 0;
        let mut transfer_crc = None;
        for field in fields {
            match field {
                Header::Text { text } => {
                    header[offset..offset + text.len()].copy_from_slice(text.as_bytes());
                    offset += text.len();
                }
                Header::Check { crc32_mpeg2 } => {
                    let value = match crc32_mpeg2 {
                        Scope::Blocks => self.blocks_crc.expect("requested in header"),
                        Scope::Transfer => {
                            *transfer_crc.get_or_insert_with(|| mpeg2(u32::MAX, body))
                        }
                    };
                    for i in 0..32 {
                        header[offset + i] = b'0' + ((value >> i) & 1) as u8;
                    }
                    offset += 32;
                }
            }
        }
        self.bytes
    }
}
