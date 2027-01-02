//! Device packets are ordered records, not code. The only variable inputs are
//! configuration bits assigned by the implementation and address ranges in the
//! device data. Local CRCs include prior check words but not transport framing.
use serde::{Deserialize, Serialize};
mod bank;
mod cache;
mod decode;
mod packed;
mod transport;
use super::configure::Packed;
pub use bank::Bank;
pub use cache::{encode_incremental, FrameCache};
pub use decode::{decode, Readback};
use packed::Config;
use std::sync::Arc;
pub use transport::{Header, Scope};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Recipe {
    pub order: Order,
    pub crc: Crc,
    pub frames: Vec<Frame>,
    /// Width in bytes of the big-endian bit count outside each emitted packet.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub block_length: Option<u8>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub header: Vec<Header>,
}

impl Recipe {
    /// A raw packet stream with no outer length fields or file header.
    pub fn new(order: Order, crc: Crc, frames: Vec<Frame>) -> Self {
        Self {
            order,
            crc,
            frames,
            block_length: None,
            header: Vec::new(),
        }
    }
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
    Umts,
    Modbus,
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
    /// Zero bytes following the suffix, charged against the configuration budget.
    #[serde(skip_serializing_if = "no_padding")]
    pub zero_pad: usize,
}

fn no_padding(bytes: &usize) -> bool {
    *bytes == 0
}

// Generate reflected tables up front rather than reversing each input byte.
const fn crc_table(polynomial: u16, reflected: bool) -> [u16; 256] {
    let mut table = [0; 256];
    let mut i = 0;
    while i < 256 {
        let mut word = (i as u16) << 8;
        let mut n = 0;
        while n < 8 {
            word = (word << 1) ^ if word & 0x8000 != 0 { polynomial } else { 0 };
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

static NORMAL: [u16; 256] = crc_table(0x1021, false);
static X25: [u16; 256] = crc_table(0x1021, true);
static UMTS: [u16; 256] = crc_table(0x8005, false);
static MODBUS: [u16; 256] = crc_table(0x8005, true);

impl Crc {
    fn initial(self) -> u16 {
        match self {
            Crc::Umts => 0,
            Crc::CcittFalse | Crc::X25 | Crc::Modbus => u16::MAX,
        }
    }

    fn update(self, mut reg: u16, bytes: &[u8]) -> u16 {
        match self {
            Crc::CcittFalse | Crc::Umts => {
                let table = if self == Crc::Umts { &UMTS } else { &NORMAL };
                for &byte in bytes {
                    let index = (reg >> 8) as u8 ^ byte;
                    reg = (reg << 8) ^ table[index as usize];
                }
            }
            Crc::X25 | Crc::Modbus => {
                let table = if self == Crc::X25 { &X25 } else { &MODBUS };
                for &byte in bytes {
                    let index = reg as u8 ^ byte;
                    reg = (reg >> 8) ^ table[index as usize];
                }
            }
        }
        reg
    }

    fn check_bytes(self, reg: u16) -> [u8; 2] {
        match self {
            Crc::CcittFalse | Crc::Umts => reg.to_be_bytes(),
            Crc::X25 => (!reg).to_le_bytes(),
            Crc::Modbus => reg.to_le_bytes(),
        }
    }
}

struct Stream {
    bytes: Vec<u8>,
    crc: Crc,
    register: u16,
    block_length: usize,
    header_len: usize,
    overhead: usize,
    blocks_crc: Option<u32>,
}

impl Stream {
    fn incoming(&self, frame: &Frame) -> u16 {
        if frame.reset {
            self.crc.initial()
        } else {
            self.register
        }
    }

    fn write(&mut self, bytes: &[u8]) {
        self.bytes.extend_from_slice(bytes);
        self.register = self.crc.update(self.register, bytes);
    }

    fn checksum(&mut self) {
        self.write(&self.crc.check_bytes(self.register));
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
        if frame.zero_pad != 0 {
            let start = self.bytes.len();
            self.bytes
                .try_reserve(frame.zero_pad)
                .map_err(|_| "zero_pad exceeds output capacity")?;
            self.bytes.resize(start + frame.zero_pad, 0);
            self.register = self.crc.update(self.register, &self.bytes[start..]);
        }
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
        if frame.zero_pad != 0 {
            self.charge(
                frame
                    .zero_pad
                    .checked_mul(8)
                    .ok_or("zero_pad bit count overflow")?,
            )?;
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
        let start = stream.begin_block();
        stream.packet(frame, payload)?;
        stream.end_block(start)
    }

    fn finish(&self, stream: &Stream) -> Result<(), String> {
        if !self.verify()? || stream.bytes.len() == stream.overhead {
            return Err("no active configuration payload".into());
        }
        Ok(())
    }
}

/// Encode one complete, binary configuration. All offsets are bit addresses,
/// independent of host byte order. Never return a prefix on an invalid frame.
pub fn encode(bits: &[u8], recipe: &Recipe) -> Result<Vec<u8>, String> {
    emit(Config::new(bits)?, recipe)
}

pub(super) fn encode_packed(bits: &Arc<Packed>, recipe: &Recipe) -> Result<Vec<u8>, String> {
    emit(Config::from_packed(Arc::clone(bits)), recipe)
}

pub(super) fn transfer_packed(
    bits: &Arc<Packed>,
    recipe: &Recipe,
    prior: Option<&FrameCache>,
) -> Result<(Vec<u8>, FrameCache, serde_json::Value), String> {
    cache::transfer(Config::from_packed(Arc::clone(bits)), recipe, prior)
}

fn emit(mut config: Config, recipe: &Recipe) -> Result<Vec<u8>, String> {
    let mut stream = Stream::new(recipe)?;
    let mut payload = Vec::new();
    for (index, frame) in recipe.frames.iter().enumerate() {
        config
            .frame(&mut stream, frame, recipe.order, &mut payload)
            .map_err(|message| format!("frame {index}: {message}"))?;
    }
    config.finish(&stream)?;
    Ok(stream.finish(&recipe.header))
}
