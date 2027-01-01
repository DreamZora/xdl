//! Device packets are ordered records, not code. The only variable inputs are
//! configuration bits assigned by the implementation and address ranges in the
//! device data. CRC fields cover every byte since reset, including prior CRCs.
use serde::{Deserialize, Serialize};
use std::ops::Range;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Recipe {
    pub order: Order,
    pub crc: Crc,
    pub frames: Vec<Frame>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Order {
    Msb,
    Lsb,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Crc {
    CcittFalse,
    X25,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Frame {
    /// (First bit, bit count). Issue this record if any selected bit is set.
    pub when: Option<(usize, usize)>,
    pub reset: bool,
    pub prefix: Vec<u8>,
    /// Number of bytes in the big-endian length field, or zero to omit it.
    pub length: u8,
    pub header_checksum: bool,
    pub data: Vec<u8>,
    /// (First bit, byte count). This follows any fixed data in the payload.
    pub source: Option<(usize, usize)>,
    pub trim: bool,
    pub checksum: bool,
    pub suffix: Vec<u8>,
}

struct Stream {
    bytes: Vec<u8>,
    crc: Crc,
    register: u16,
}

impl Stream {
    fn write(&mut self, bytes: &[u8]) {
        self.bytes.extend_from_slice(bytes);
        for &byte in bytes {
            let input = match self.crc {
                Crc::CcittFalse => byte,
                Crc::X25 => byte.reverse_bits(),
            };
            self.register ^= u16::from(input) << 8;
            for _ in 0..8 {
                let reduce = self.register & 0x8000 != 0;
                self.register <<= 1;
                if reduce {
                    self.register ^= 0x1021;
                }
            }
        }
    }

    fn checksum(&mut self) {
        self.write(&match self.crc {
            Crc::CcittFalse => self.register.to_be_bytes(),
            Crc::X25 => (!self.register.reverse_bits()).to_le_bytes(),
        });
    }

    fn packet(&mut self, frame: &Frame, payload: &[u8]) -> Result<(), String> {
        if frame.reset {
            self.register = u16::MAX;
        }
        self.write(&frame.prefix);
        match frame.length {
            0 => (),
            1 if payload.len() <= u8::MAX as usize => self.write(&[payload.len() as u8]),
            2 if payload.len() <= u16::MAX as usize => {
                self.write(&(payload.len() as u16).to_be_bytes());
            }
            _ => {
                return Err(format!(
                    "cannot encode {} bytes with a {}-byte length",
                    payload.len(),
                    frame.length
                ))
            }
        }
        if frame.header_checksum {
            self.checksum();
        }
        self.write(payload);
        if frame.checksum {
            self.checksum();
        }
        self.write(&frame.suffix);
        Ok(())
    }
}

const CONDITION: u8 = 1;
const SOURCE: u8 = 2;
const SENT: u8 = 4;

struct Config<'a> {
    bits: &'a [u8],
    coverage: Vec<u8>,
    remaining: usize,
}

impl Config<'_> {
    fn select(&mut self, start: usize, size: usize, usage: u8) -> Result<Range<usize>, String> {
        let end = start
            .checked_add(size)
            .filter(|&end| end <= self.bits.len() && end > start)
            .ok_or_else(|| format!("invalid configuration range: {size} bits at {start}"))?;
        self.remaining = self
            .remaining
            .checked_sub(size)
            .ok_or("configuration scan budget exceeded")?;
        for flags in &mut self.coverage[start..end] {
            *flags |= usage;
        }
        Ok(start..end)
    }

    fn frame(
        &mut self,
        stream: &mut Stream,
        frame: &Frame,
        order: Order,
        payload: &mut Vec<u8>,
    ) -> Result<(), String> {
        if frame.prefix.len() + frame.data.len() + frame.suffix.len() > 256 {
            return Err("more than 256 fixed bytes in a frame".into());
        }
        if frame.length > 2 {
            return Err("length field must occupy zero, one or two bytes".into());
        }
        let enabled = match frame.when {
            Some((start, size)) => {
                let range = self.select(start, size, CONDITION)?;
                self.bits[range].contains(&1)
            }
            None => true,
        };
        let source = match frame.source {
            Some((start, bytes)) => {
                let size = bytes.checked_mul(8).ok_or("source bit count overflow")?;
                let flags = if enabled { SOURCE | SENT } else { SOURCE };
                Some(self.select(start, size, flags)?)
            }
            None => None,
        };
        if !enabled {
            return Ok(());
        }
        payload.clear();
        payload.extend_from_slice(&frame.data);
        if let Some(range) = source {
            payload.extend(self.bits[range].as_chunks::<8>().0.iter().map(|chunk| {
                let byte = chunk.iter().fold(0u8, |packed, &bit| (packed << 1) | bit);
                match order {
                    Order::Msb => byte,
                    Order::Lsb => byte.reverse_bits(),
                }
            }));
        }
        if frame.trim {
            while payload.last() == Some(&0) {
                payload.pop();
            }
        }
        stream.packet(frame, payload)
    }
}

/// Encode one complete, binary configuration. All offsets are bit addresses,
/// independent of host byte order. Never return a prefix on an invalid frame.
pub fn encode(bits: &[u8], recipe: &Recipe) -> Result<Vec<u8>, String> {
    if let Some(at) = bits.iter().position(|&bit| bit > 1) {
        return Err(format!("non-binary configuration bit at {at}"));
    }
    let mut config = Config {
        bits,
        coverage: vec![0; bits.len()],
        // Prevent a small description from repeatedly expanding a large bank.
        remaining: bits.len().saturating_mul(64).max(65_536),
    };
    let mut stream = Stream {
        bytes: Vec::new(),
        crc: recipe.crc,
        register: u16::MAX,
    };
    let mut payload = Vec::new();
    for (index, frame) in recipe.frames.iter().enumerate() {
        config
            .frame(&mut stream, frame, recipe.order, &mut payload)
            .map_err(|message| format!("frame {index}: {message}"))?;
    }
    let mut sent = false;
    for (at, &flags) in config.coverage.iter().enumerate() {
        if flags == 0 {
            return Err(format!("unreferenced configuration bit at {at}"));
        }
        if flags & SOURCE != 0 && flags & SENT == 0 && bits[at] != 0 {
            return Err(format!("omitted nonzero source bit at {at}"));
        }
        sent |= flags & SENT != 0;
    }
    if !sent || stream.bytes.is_empty() {
        return Err("no active configuration payload".into());
    }
    Ok(stream.bytes)
}
