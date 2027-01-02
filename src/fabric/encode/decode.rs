//! Recover only the bits evidenced by this transfer. A canonical replay checks
//! all derived fields, but cannot tell whether a compatible site was in use.
use super::{encode_packed, Config, Frame, Order, Packed, Recipe, Stream};
use crate::fabric::{configure::Values, Device};
use std::{collections::HashMap, sync::Arc};

#[derive(Debug)]
pub struct Readback {
    values: Packed,
    transmitted: Packed,
    pub packets: usize,
    pub skipped: usize,
    pub trimmed_bytes: usize,
}

impl Readback {
    pub fn bit(&self, address: u32) -> Option<bool> {
        let bit = address as usize;
        (bit < self.values.len()).then(|| self.values.bit(bit) != 0)
    }

    pub fn sent(&self, address: u32) -> bool {
        let bit = address as usize;
        bit < self.transmitted.len() && self.transmitted.bit(bit) != 0
    }

    pub(super) fn write(
        &mut self,
        address: usize,
        order: Order,
        byte: u8,
        bit: usize,
    ) -> Result<(), String> {
        let shift = match order {
            Order::Lsb => bit,
            Order::Msb => 7 - bit,
        };
        let value = (byte >> shift) & 1;
        if self.transmitted.bit(address) != 0 && self.values.bit(address) != value {
            return Err(format!(
                "inconsistent copies of configuration bit {address}"
            ));
        }
        self.values.put(address, value);
        self.transmitted.put(address, 1);
        Ok(())
    }
}

struct Packet<'a> {
    frame: &'a Frame,
    maximum: usize,
    overhead: usize,
    outer: usize,
    last: bool,
    alternative: usize,
}

fn integer(data: &[u8]) -> Option<usize> {
    data.iter().try_fold(0usize, |n, &byte| {
        n.checked_mul(256)?.checked_add(byte as usize)
    })
}

impl Packet<'_> {
    // Match the fixed bytes as well as lengths. The same coordinates may
    // occur in several passes with different payloads.
    fn payload<'a>(&self, input: &mut &'a [u8]) -> Option<&'a [u8]> {
        let f = self.frame;
        let (length, body) = input.split_at_checked(self.outer)?;
        let after_prefix = body.strip_prefix(f.prefix.as_slice())?;
        let (inner, rest) = after_prefix.split_at_checked(usize::from(f.length))?;
        let size = if !inner.is_empty() {
            integer(inner)?
        } else if !f.trim {
            self.maximum
        } else if !length.is_empty() {
            (integer(length)? / 8).checked_sub(self.overhead)?
        } else if self.last {
            body.len().checked_sub(self.overhead)?
        } else {
            return None;
        };
        if size > self.maximum || (!f.trim && size != self.maximum) {
            return None;
        }
        let total = self.overhead.checked_add(size)?;
        if !length.is_empty() && integer(length)? != total.checked_mul(8)? {
            return None;
        }
        let (packet, tail) = body.split_at_checked(total)?;
        let payload = rest
            .get(2 * usize::from(f.header_checksum)..)?
            .get(..size)?;
        let fixed = payload.len().min(f.data.len());
        if payload[..fixed] != f.data[..fixed]
            || f.data[fixed..].iter().any(|&b| b != 0)
            || (f.trim && payload.last() == Some(&0))
            || !packet[..total - f.zero_pad].ends_with(&f.suffix)
        {
            return None;
        }
        *input = tail;
        Some(payload)
    }
}

fn plan(recipe: &Recipe, bits: usize) -> Result<Vec<Packet<'_>>, String> {
    // Legacy data may never have been used for encoding. Validate all ranges
    // and budgets, including those of skipped frames, before addressing bits.
    let mut bounds = Config::from_packed(Arc::new(Packed::zeroed(bits)));
    let outer = usize::from(recipe.block_length.unwrap_or(0));
    let mut packets = Vec::with_capacity(recipe.frames.len());
    for (index, frame) in recipe.frames.iter().enumerate() {
        bounds
            .enabled(frame)
            .map_err(|e| format!("frame {index}: {e}"))?;
        let last = index + 1 == recipe.frames.len();
        if frame.trim && frame.length == 0 && outer == 0 && !last {
            return Err(format!(
                "frame {index}: cannot delimit trimmed payload without length"
            ));
        }
        let variable = if let Some(bank) = &frame.bank {
            bank.validate_read(&mut bounds)?
        } else {
            frame.source.map_or(0, |(_, count)| count)
        };
        let maximum = frame.data.len() + variable;
        let overhead = frame.prefix.len()
            + usize::from(frame.length)
            + 2 * usize::from(frame.header_checksum)
            + 2 * usize::from(frame.checksum)
            + frame.suffix.len()
            + frame.zero_pad;
        packets.push(Packet {
            frame,
            maximum,
            overhead,
            outer,
            last,
            alternative: index + 1,
        });
    }
    index_alternatives(&mut packets);
    Ok(packets)
}

// Once the first packet of a run matches, skipping that run leaves the
// same input at the cursor. Its next consumer must have compatible fixed
// bytes. Chain equal tags backwards, stopping at mandatory packets or a
// change of field offsets. All actual matches still go through payload().
fn index_alternatives(packets: &mut [Packet<'_>]) {
    let mut tags = HashMap::new();
    let mut shape = None;
    let mut boundary = packets.len();
    let mut end = boundary;
    for i in (0..packets.len()).rev() {
        let f = packets[i].frame;
        if f.when.is_none() {
            shape = None;
        } else {
            if i > 0 && packets[i - 1].frame.when == f.when {
                continue; // Only a run's first packet can consume the cursor.
            }
            // A trimmed payload may omit fixed trailing zeros. The prefix
            // is always present, even for a completely trimmed payload.
            let data = if f.trim { &[][..] } else { f.data.as_slice() };
            let gap = if data.is_empty() {
                0
            } else {
                usize::from(f.length) + 2 * usize::from(f.header_checksum)
            };
            let layout = (f.prefix.len(), gap, data.len());
            if shape != Some(layout) {
                shape = Some(layout);
                boundary = end;
                tags = HashMap::new();
            }
            packets[i].alternative = tags
                .insert((f.prefix.as_slice(), data), i)
                .unwrap_or(boundary);
        }
        end = i;
    }
}

#[derive(Clone, Copy)]
struct Payload<'a> {
    index: usize,
    data: &'a [u8],
}

fn restore(
    device: &Device,
    image: &[u8],
    packets: &[Packet<'_>],
    selected: &[Payload<'_>],
) -> Result<Readback, String> {
    let bits = device.bits as usize;
    let recipe = &device.recipe;
    let mut result = Readback {
        values: Packed::zeroed(bits),
        transmitted: Packed::zeroed(bits),
        packets: selected.len(),
        skipped: packets.len() - selected.len(),
        trimmed_bytes: 0,
    };
    for &Payload { index, data } in selected {
        let packet = &packets[index];
        let f = packet.frame;
        result.trimmed_bytes += packet.maximum - data.len();
        let mut bytes = &data[f.data.len().min(data.len())..];
        if let Some((start, _)) = f.source {
            for (i, &byte) in bytes.iter().enumerate() {
                for bit in 0..8 {
                    result.write(start + i * 8 + bit, recipe.order, byte, bit)?;
                }
            }
        } else if let Some(bank) = &f.bank {
            bank.read(&mut bytes, recipe.order, &mut result)?;
        }
    }

    let values = Arc::new(result.values);
    let mut config = Config::from_packed(Arc::clone(&values));
    let mut active = selected.iter().peekable();
    for (index, frame) in recipe.frames.iter().enumerate() {
        let included = active.next_if(|p| p.index == index).is_some();
        if let Some((start, count)) = frame.when {
            if config.any(start, count)? != included {
                return Err(format!("frame {index}: inconsistent condition"));
            }
        }
    }
    // Includes all fixed headers, padding, ECC, local and outer CRCs, and
    // the rule forbidding unreferenced or silently omitted nonzero bits.
    drop(config);
    let expected = encode_packed(&values, recipe)?;
    if expected != image {
        let byte = expected
            .iter()
            .zip(image)
            .take_while(|(a, b)| a == b)
            .count();
        return Err(format!(
            "noncanonical image or invalid check field at byte {byte}"
        ));
    }
    result.values = Arc::into_inner(values).expect("only this readback holds the recovered bits");
    Ok(result)
}

/// Decode a complete, unambiguous packet stream with the supplied device.
/// Conditional packets are tried as runs sharing the same predicate. Only a
/// unique configuration reproducing every byte is returned.
pub fn decode(device: &Device, image: &[u8]) -> Result<Readback, String> {
    let recipe = &device.recipe;
    let header = Stream::new(recipe)?.header_len;
    let body = image.get(header..).ok_or("truncated image header")?;
    let bits = device.bits as usize;
    let packets = plan(recipe, bits)?;
    let mut chosen = Vec::new();
    let trial = bits
        .saturating_add(image.len())
        .saturating_add(packets.len());
    let mut remaining = trial.saturating_mul(32).max(65536);
    let mut answer = None;
    let mut error = None;
    let mut furthest = (0, 0);
    // A single mutable trail suffices for depth-first search. Do not copy
    // the configuration or recurse once per optional tile.
    let mut choices = vec![(0, body, 0)];
    while let Some((mut start, mut input, keep)) = choices.pop() {
        chosen.truncate(keep);
        while start < packets.len() {
            let condition = packets[start].frame.when;
            let mut end = start + 1;
            if condition.is_some() {
                while end < packets.len() && packets[end].frame.when == condition {
                    end += 1;
                }
            }
            remaining = remaining
                .checked_sub(end - start)
                .ok_or("conditional packet search budget exceeded")?;
            let before = input;
            let count = chosen.len();
            let complete = (start..end).all(|index| {
                if let Some(data) = packets[index].payload(&mut input) {
                    chosen.push(Payload { index, data });
                    true
                } else {
                    false
                }
            });
            if complete {
                if condition.is_some() {
                    choices.push((packets[start].alternative, before, count));
                }
            } else {
                if condition.is_none() {
                    furthest = furthest.max((image.len() - before.len(), start));
                    break;
                }
                // If only a later member failed, the first tag still
                // constrains the next run at this unchanged cursor.
                if chosen.len() > count {
                    end = packets[start].alternative;
                }
                input = before;
                chosen.truncate(count);
            }
            start = end;
        }
        if start != packets.len() || !input.is_empty() {
            if start == packets.len() {
                furthest = furthest.max((image.len() - input.len(), start));
            }
            continue;
        }
        // Full trials need another configuration scan, not just a tag match.
        remaining = remaining
            .checked_sub(trial)
            .ok_or("conditional packet search budget exceeded")?;
        match restore(device, image, &packets, &chosen) {
            Ok(found) if answer.is_none() => answer = Some(found),
            Ok(_) => return Err("ambiguous conditional image".into()),
            Err(reason) => {
                error.get_or_insert(reason);
            }
        }
    }
    answer.ok_or_else(|| {
        error.unwrap_or_else(|| {
            format!(
                "invalid or truncated frame {} at byte {}",
                furthest.1, furthest.0
            )
        })
    })
}
