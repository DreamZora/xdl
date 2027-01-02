//! In-process only. A hit authorizes reuse of wire bytes, never skipping
//! validation of the current configuration or of its transmission coverage.
use super::{Config, Frame, Order, Packed, Recipe, Stream};
use serde::Serialize;
use serde_json::Value;
use std::sync::Arc;

/// One successful transfer. No input path or serialized checkpoint can
/// populate this state. Retain it only after publishing the corresponding image.
#[derive(Debug, Clone)]
pub struct FrameCache {
    recipe: Arc<Recipe>,
    packed: Arc<Packed>,
    packets: Vec<Option<Packet>>,
}

#[derive(Debug, Clone)]
struct Packet {
    bytes: Arc<[u8]>,
    incoming: u16,
    outgoing: u16,
}

impl Packet {
    fn payload(&self, frame: &Frame) -> &[u8] {
        let head =
            frame.prefix.len() + frame.length as usize + 2 * usize::from(frame.header_checksum);
        let tail = frame.suffix.len() + frame.zero_pad + 2 * usize::from(frame.checksum);
        &self.bytes[head..self.bytes.len() - tail]
    }
}

#[derive(Default, Serialize)]
struct Report {
    invalidated: Option<&'static str>,
    frames: usize,
    reused_frames: usize,
    rebuilt_frames: usize,
    skipped_frames: usize,
    reused_bytes: usize,
    rebuilt_bytes: usize,
    replayed_crc_frames: usize,
    newly_enabled_frames: usize,
    changed_payload_frames: usize,
    changed_crc_frames: usize,
    first_rebuilt_frame: Option<usize>,
    reused_records: usize,
    rebuilt_records: usize,
}

struct Transfer {
    stream: Stream,
    payload: Vec<u8>,
    report: Report,
}

impl Transfer {
    fn frame(
        &mut self,
        index: usize,
        config: &mut Config,
        frame: &Frame,
        order: Order,
        prior: Option<&FrameCache>,
    ) -> Result<Option<Packet>, String> {
        if !config.enabled(frame)? {
            // A suppressed packet cannot reset or otherwise advance the CRC.
            self.report.skipped_frames += 1;
            return Ok(None);
        }
        // Cache only inner bytes. Even a hit contributes to the current
        // transfer's lengths and both whole-image checksum domains.
        let start = self.stream.begin_block();
        let packet = self.packet(index, config, frame, order, prior)?;
        self.stream.end_block(start)?;
        Ok(Some(packet))
    }

    fn packet(
        &mut self,
        index: usize,
        config: &mut Config,
        frame: &Frame,
        order: Order,
        prior: Option<&FrameCache>,
    ) -> Result<Packet, String> {
        let old = prior.and_then(|cache| {
            cache.packets[index]
                .as_ref()
                .map(|packet| (packet, cache.packed.bytes()))
        });
        let mut same = old.is_some_and(|(_, bits)| {
            frame
                .source
                .is_none_or(|(start, bytes)| config.unchanged(bits, start..start + bytes * 8))
        });

        if !same || frame.bank.is_some() {
            config.payload(frame, order, &mut self.payload);
        }
        if let Some(bank) = &frame.bank {
            // The recipe is identical and banks cannot be trimmed. A record
            // therefore has the same payload offset even if a previous packet
            // changed length. Record-local checks travel with the bytes;
            // bank-wide checks, ranges, padding and budgets are reevaluated.
            let saved = old.map(|(packet, bits)| (packet.payload(frame), bits));
            bank.append(
                config,
                order,
                &mut self.payload,
                |cfg, source, size, out| {
                    if let Some((data, bits)) = saved {
                        if cfg.unchanged(bits, source) {
                            let offset = out.len();
                            out.extend_from_slice(&data[offset..offset + size]);
                            self.report.reused_records += 1;
                            return true;
                        }
                    }
                    self.report.rebuilt_records += 1;
                    same = false;
                    false
                },
            )?;
        }

        let start = self.stream.bytes.len();
        let incoming = self.stream.incoming(frame);
        if let Some((packet, _)) = old.filter(|_| same) {
            if packet.incoming == incoming || !(frame.header_checksum || frame.checksum) {
                self.report.reused_frames += 1;
                self.report.reused_bytes += packet.bytes.len();
                if packet.incoming == incoming {
                    self.stream.bytes.extend_from_slice(&packet.bytes);
                    self.stream.register = packet.outgoing;
                    return Ok(packet.clone());
                }
                // No checksum field in this packet, but a later packet may
                // depend on the new result of processing the same bytes.
                self.stream.write(&packet.bytes);
                self.report.replayed_crc_frames += 1;
                return Ok(Packet {
                    bytes: Arc::clone(&packet.bytes),
                    incoming,
                    outgoing: self.stream.register,
                });
            }
            self.report.changed_crc_frames += 1;
            self.stream.packet(frame, packet.payload(frame))?;
        } else {
            if old.is_some() {
                self.report.changed_payload_frames += 1;
            } else if prior.is_some() {
                self.report.newly_enabled_frames += 1;
            }
            self.stream.packet(frame, &self.payload)?;
        }
        let bytes = &self.stream.bytes[start..];
        self.report.first_rebuilt_frame.get_or_insert(index);
        self.report.rebuilt_frames += 1;
        self.report.rebuilt_bytes += bytes.len();
        Ok(Packet {
            bytes: Arc::from(bytes),
            incoming,
            outgoing: self.stream.register,
        })
    }
}

/// Compare actual packed bits against the previous published transfer.
/// Return the complete image and a replacement cache, leaving the input
/// cache intact even if this request or a later publication step fails.
pub fn encode_incremental(
    bits: &[u8],
    recipe: &Recipe,
    prior: Option<&FrameCache>,
) -> Result<(Vec<u8>, FrameCache, Value), String> {
    transfer(Config::new(bits)?, recipe, prior)
}

pub(super) fn transfer(
    mut config: Config,
    recipe: &Recipe,
    prior: Option<&FrameCache>,
) -> Result<(Vec<u8>, FrameCache, Value), String> {
    let invalidated = match prior {
        None => Some("cold"),
        Some(cache) if cache.recipe.as_ref() != recipe => Some("recipe"),
        Some(cache) if cache.packed.len() != config.bits.len() => Some("size"),
        Some(_) => None,
    };
    let prior = prior.filter(|_| invalidated.is_none());
    let mut transfer = Transfer {
        stream: Stream::new(recipe)?,
        payload: Vec::new(),
        report: Report {
            invalidated,
            frames: recipe.frames.len(),
            ..Report::default()
        },
    };
    let mut packets = Vec::with_capacity(recipe.frames.len());
    for (index, frame) in recipe.frames.iter().enumerate() {
        let packet = transfer
            .frame(index, &mut config, frame, recipe.order, prior)
            .map_err(|message| format!("frame {index}: {message}"))?;
        packets.push(packet);
    }
    config.finish(&transfer.stream)?;
    let cache = FrameCache {
        recipe: prior.map_or_else(
            || Arc::new(recipe.clone()),
            |previous| Arc::clone(&previous.recipe),
        ),
        packed: config.bits,
        packets,
    };
    transfer.report.rebuilt_bytes += transfer.stream.overhead;
    let report = serde_json::to_value(transfer.report).map_err(|e| e.to_string())?;
    Ok((transfer.stream.finish(&recipe.header), cache, report))
}
