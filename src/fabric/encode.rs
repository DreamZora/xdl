//! Device packets are ordered records, not code. The only variable inputs are
//! configuration bits assigned by the implementation and address ranges in the
//! device data. CRC fields cover every byte since reset, including prior CRCs.
use serde::{Deserialize, Serialize};
mod bank;
mod cache;
mod packed;
pub use bank::Bank;
pub use cache::{encode_incremental, FrameCache};
use packed::Config;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Recipe {
    pub order: Order,
    pub crc: Crc,
    pub frames: Vec<Frame>,
}

#[derive(Debug, Clone, PartialEq, Eq, Copy, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Order {
    Msb,
    Lsb,
}

#[derive(Debug, Clone, PartialEq, Eq, Copy, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Crc {
    CcittFalse,
    X25,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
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
    /// Complete addressed frames; an alternative to a single source range.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bank: Option<Bank>,
    pub trim: bool,
    pub checksum: bool,
    pub suffix: Vec<u8>,
}

// Both protocols use x^16+x^12+x^5+1. Keep the X25 register in
// reflected form so the inner loop does not have to reverse each byte.
const fn crc_table(reflected: bool) -> [u16; 256] {
    let mut table = [0; 256];
    let mut i = 0;
    while i < 256 {
        let mut word = (i as u16) << 8;
        let mut n = 0;
        while n < 8 {
            word = (word << 1) ^ if word & 0x8000 != 0 { 0x1021 } else { 0 };
            n += 1;
        }
        if reflected {
            table[(i as u8).reverse_bits() as usize] = word.reverse_bits();
        } else {
            table[i] = word;
        }
        i += 1;
    }
    table
}

static NORMAL: [u16; 256] = crc_table(false);
static REFLECTED: [u16; 256] = crc_table(true);

struct Stream {
    bytes: Vec<u8>,
    crc: Crc,
    register: u16,
}

impl Stream {
    fn new(crc: Crc) -> Self {
        Self {
            bytes: Vec::new(),
            crc,
            register: u16::MAX,
        }
    }

    fn incoming(&self, frame: &Frame) -> u16 {
        if frame.reset {
            u16::MAX
        } else {
            self.register
        }
    }

    fn write(&mut self, bytes: &[u8]) {
        self.bytes.extend_from_slice(bytes);
        let mut reg = self.register;
        match self.crc {
            Crc::CcittFalse => {
                for &byte in bytes {
                    let index = (reg >> 8) as u8 ^ byte;
                    reg = (reg << 8) ^ NORMAL[index as usize];
                }
            }
            Crc::X25 => {
                for &byte in bytes {
                    let index = reg as u8 ^ byte;
                    reg = (reg >> 8) ^ REFLECTED[index as usize];
                }
            }
        }
        self.register = reg;
    }

    fn checksum(&mut self) {
        self.write(&match self.crc {
            Crc::CcittFalse => self.register.to_be_bytes(),
            Crc::X25 => (!self.register).to_le_bytes(),
        });
    }

    fn packet(&mut self, frame: &Frame, payload: &[u8]) -> Result<(), String> {
        self.register = self.incoming(frame);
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

impl Config {
    fn enabled(&mut self, frame: &Frame) -> Result<bool, String> {
        if frame.prefix.len() + frame.data.len() + frame.suffix.len() > 256 {
            return Err("more than 256 fixed bytes in a frame".into());
        }
        if frame.length > 2 {
            return Err("length field must occupy zero, one or two bytes".into());
        }
        if frame.bank.is_some() && (frame.when.is_some() || frame.trim || frame.source.is_some()) {
            return Err("bank cannot be combined with when, trim or source".into());
        }
        let enabled = match frame.when {
            Some((start, size)) => self.any(start, size)?,
            None => true,
        };
        if let Some((start, bytes)) = frame.source {
            let size = bytes.checked_mul(8).ok_or("source bit count overflow")?;
            self.cover(start, size, enabled)?;
        }
        Ok(enabled)
    }

    fn payload(&self, frame: &Frame, order: Order, payload: &mut Vec<u8>) {
        payload.clear();
        payload.extend_from_slice(&frame.data);
        if let Some((start, bytes)) = frame.source {
            self.append(start, bytes, payload);
            if matches!(order, Order::Msb) {
                for byte in &mut payload[frame.data.len()..] {
                    *byte = byte.reverse_bits();
                }
            }
        }
        if frame.trim {
            while payload.last() == Some(&0) {
                payload.pop();
            }
        }
    }

    fn frame(
        &mut self,
        stream: &mut Stream,
        frame: &Frame,
        order: Order,
        payload: &mut Vec<u8>,
    ) -> Result<(), String> {
        if !self.enabled(frame)? {
            return Ok(());
        }
        self.payload(frame, order, payload);
        if let Some(bank) = &frame.bank {
            bank.append(self, order, payload, |_, _, _, _| false)?;
        }
        stream.packet(frame, payload)
    }

    fn finish(&self, stream: &Stream) -> Result<(), String> {
        if !self.verify()? || stream.bytes.is_empty() {
            return Err("no active configuration payload".into());
        }
        Ok(())
    }
}

/// Encode one complete, binary configuration. All offsets are bit addresses,
/// independent of host byte order. Never return a prefix on an invalid frame.
pub fn encode(bits: &[u8], recipe: &Recipe) -> Result<Vec<u8>, String> {
    let mut config = Config::new(bits)?;
    let mut stream = Stream::new(recipe.crc);
    let mut payload = Vec::new();
    for (index, frame) in recipe.frames.iter().enumerate() {
        config
            .frame(&mut stream, frame, recipe.order, &mut payload)
            .map_err(|message| format!("frame {index}: {message}"))?;
    }
    config.finish(&stream)?;
    Ok(stream.bytes)
}
