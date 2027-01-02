//! Map exact memory geometry and port behavior. Holds and clears belong
//! to the visible read result, never to the initialized storage array.
mod narrow;

use super::lut::{Network, HIGH, LOW};
use super::{bus, heterogeneous, Cell, Circuit, Clock, Device, Net, Word};
use crate::fabric::description::memory::{PortMode, Shape};
use crate::ir::{Bin, Design, Id, Memory, ReadMode};
use crate::rtlil::bits::{binary, Logic};
use std::collections::HashMap;

fn check(memory: &Memory, named: bool) -> Result<(), String> {
    if memory.read.domain != memory.domain
        || !(memory.read.mode == ReadMode::Old || named && memory.read.mode == ReadMode::New)
    {
        let reason = if named {
            "requires synchronous same-domain read_old or read_new"
        } else {
            "requires synchronous same-domain read_old"
        };
        return Err(failure(memory, reason));
    }
    if !named && memory.initial.is_none() {
        return Err(failure(
            memory,
            "cannot encode uninitialized bits as known data",
        ));
    }
    if memory.write.is_none() {
        return Err(failure(memory, "no ROM mapping"));
    }
    Ok(())
}

#[derive(Clone, Copy)]
pub(super) struct Plan {
    shape: Shape,
    // D, not Q: the hard read port samples these low bits at the read edge.
    lane: Option<Id>,
}

// Enumerate exact width partitions. Test canonical signatures, never the
// device author's names. A shared port still needs a proof at connection time.
fn choices(
    memory: &Memory,
    modes: &HashMap<&str, usize>,
    narrow: Option<narrow::Read>,
) -> Result<Vec<Plan>, String> {
    check(memory, true)?;
    let masked = memory.write.as_ref().unwrap().mask.is_some();
    let mut widths = Vec::new();
    for i in 1..=memory.width.isqrt() {
        if memory.width.is_multiple_of(i) {
            widths.push(i);
            if i != memory.width / i {
                widths.push(memory.width / i);
            }
        }
    }
    widths.sort_unstable_by(|a, b| b.cmp(a));
    let behaviors: &[_] = if memory.read.mode == ReadMode::New {
        &[
            PortMode::ReadNew,
            PortMode::SharedHold,
            PortMode::CollisionUndefined,
        ]
    } else {
        &[
            PortMode::ReadOld,
            PortMode::FallingWrite,
            PortMode::SharedHold,
            PortMode::CollisionUndefined,
        ]
    };
    let mut choices = Vec::new();
    for width in widths {
        for &mode in behaviors {
            for write_high in [true, false] {
                for mask_high in [None, Some(true), Some(false)] {
                    if masked && mask_high.is_none() {
                        continue;
                    }
                    let shape = Shape {
                        mode,
                        width,
                        read_width: width,
                        write_high,
                        mask_high,
                        initialized: memory.initial.is_some(),
                    };
                    if modes
                        .get(shape.kind(memory.depth).as_str())
                        .is_some_and(|&n| n >= memory.width / width)
                    {
                        choices.push(Plan { shape, lane: None });
                    }
                    // Splitting the write word across independent banks would
                    // also split its lanes. Only a full-word bank fits here.
                    if width == memory.width
                        && matches!(mode, PortMode::ReadOld | PortMode::CollisionUndefined)
                    {
                        if let Some(read) = narrow {
                            let shape = Shape {
                                read_width: read.width,
                                ..shape
                            };
                            if modes.contains_key(shape.kind(memory.depth).as_str()) {
                                choices.push(Plan {
                                    shape,
                                    lane: Some(read.input),
                                });
                            }
                        }
                    }
                }
            }
        }
    }
    if choices.is_empty() {
        if memory.initial.is_none() {
            return Err(failure(
                memory,
                "no matching memory geometry and behavior for uninitialized bits; require an explicit unknown power-up mode",
            ));
        }
        let behavior = if memory.read.mode == ReadMode::Old {
            "read_old"
        } else {
            "read_new"
        };
        return Err(failure(
            memory,
            &format!("no matching memory geometry, {behavior} behavior and write mask"),
        ));
    }
    Ok(choices)
}

/// Keep alternative modes and banking choices until actual placement. In
/// particular, a cheaper single block may have no access to an address bus.
pub(super) fn covers(
    design: &Design,
    bindings: &HashMap<&str, Id>,
    modes: &HashMap<&str, usize>,
    mut lower: impl FnMut(&[Plan]) -> Result<Vec<(String, Circuit)>, String>,
) -> Result<Vec<(String, Circuit)>, String> {
    let mut options = Vec::new();
    let mut count = 1usize;
    let narrow = modes
        .keys()
        .any(|m| m.starts_with("ram_") && m.contains(":read-"))
        .then(|| narrow::find(design, bindings));
    for (i, memory) in design.memories.iter().enumerate() {
        let variants = choices(memory, modes, narrow.as_ref().and_then(|reads| reads[i]))?;
        count = count
            .checked_mul(variants.len())
            .filter(|&n| n <= 64)
            .ok_or_else(|| failure(memory, "memory mapping search budget exceeded (64 plans)"))?;
        options.push(variants);
    }
    let mut covers = Vec::new();
    let mut failure = None;
    for index in 0..count {
        let mut position = index;
        let plan: Vec<_> = options
            .iter()
            .map(|modes| {
                let selected = modes[position % modes.len()];
                position /= modes.len();
                selected
            })
            .collect();
        match lower(&plan) {
            Ok(variants) => covers.extend(
                variants
                    .into_iter()
                    .map(|(label, circuit)| (format!("memory-{index}-{label}"), circuit)),
            ),
            Err(message) => {
                failure.get_or_insert(message);
            }
        }
    }
    if covers.is_empty() {
        Err(failure.expect("at least one memory plan"))
    } else {
        Ok(covers)
    }
}

// Keep the three schema 1 signatures, matching order and pin polarities.
fn legacy(memory: &Memory, modes: &HashMap<&str, usize>) -> Result<(Shape, String), String> {
    check(memory, false)?;
    let geometry = format!("{}x{}", memory.depth, memory.width);
    let (mode, kind) = [
        (PortMode::ReadOld, "old"),
        (PortMode::FallingWrite, "fall"),
        (PortMode::SharedHold, "hold"),
    ]
    .into_iter()
    .map(|(mode, name)| (mode, format!("ram_{name}_{geometry}")))
    .find(|(_, kind)| modes.contains_key(kind.as_str()))
    .ok_or_else(|| failure(memory, "no matching memory geometry and port mode"))?;
    Ok((
        Shape {
            mode,
            width: memory.width,
            read_width: memory.width,
            write_high: true,
            mask_high: Some(mode == PortMode::SharedHold),
            initialized: true,
        },
        kind,
    ))
}

pub(super) struct Bank<'a> {
    memory: &'a Memory,
    clock: Clock,
    kind: String,
    shape: Shape,
    lane: Option<Id>,
    raw: Word,
    valid: Option<Net>,
}

#[derive(Clone)]
pub(super) struct Direct {
    banks: std::ops::Range<usize>,
    enable: Net,
    direction: Net,
}

// The original equations may be the only routable version. Keep their
// existing identity and allow both mappings through physical verification.
pub(super) fn control_covers(
    logic: Network,
    device: &Device,
    controls: Vec<Direct>,
) -> Result<Vec<(String, Circuit)>, String> {
    if controls.is_empty() {
        return heterogeneous::covers(logic, device);
    }
    let mut direct = logic.fork_for_cover();
    for item in controls {
        for cell in &mut direct.cells[item.banks] {
            cell.inputs.insert("EN".into(), item.enable);
            cell.inputs.insert("WE".into(), item.direction);
        }
    }
    let original = heterogeneous::covers(logic, device);
    let Ok(mut optimized) = heterogeneous::covers(direct, device) else {
        return original;
    };
    for (name, _) in &mut optimized {
        name.push_str("-shared-enable");
    }
    if let Ok(others) = original {
        optimized.extend(others);
    }
    Ok(optimized)
}

impl<'a> Bank<'a> {
    pub fn allocate(
        memory: &'a Memory,
        clock: Clock,
        logic: &mut Network,
        modes: &HashMap<&str, usize>,
        plan: Option<Plan>,
    ) -> Result<Self, String> {
        let (shape, kind) = match plan {
            Some(Plan { shape, .. }) => (shape, shape.kind(memory.depth)),
            None => legacy(memory, modes)?,
        };
        Ok(Self {
            memory,
            clock,
            kind,
            shape,
            lane: plan.and_then(|p| p.lane),
            raw: logic.word(memory.width / (shape.width / shape.read_width)),
            valid: (clock.reset.is_some() || has_spare_address(memory.depth)).then(|| logic.net()),
        })
    }

    pub fn result(&self, logic: &mut Network) -> Word {
        let bits: Word = self
            .raw
            .iter()
            .map(|&bit| self.valid.map_or(bit, |v| logic.and(v, bit)))
            .collect();
        if self.lane.is_some() {
            // The only observable use is the proven selection tree. Alias
            // all its leaves to Q so ordinary gate reduction drops the muxes.
            // A tapped selector register remains live through its other uses.
            bits.repeat(self.shape.width / self.shape.read_width)
        } else {
            bits
        }
    }

    pub fn connect(self, logic: &mut Network, values: &[Word]) -> Result<Option<Direct>, String> {
        let m = self.memory;
        let write = m.write.as_ref().expect("checked write port");
        let read = &m.read;
        let re = read.enable.map_or(HIGH, |id| values[id][0]);
        let we = values[write.enable][0];
        let ra = &values[read.address];
        let wa = &values[write.address];
        if self.shape.mode == PortMode::SharedHold {
            if ra != wa {
                return Err(failure(
                    m,
                    "shared port requires identical read and write addresses",
                ));
            }
            // Prove exclusion from the actual logic, not port names or a
            // user promise. A nonconstant result is not sufficient evidence.
            if !logic.exclusive(re, we) {
                return Err(failure(
                    m,
                    if read.mode == ReadMode::Old {
                        "cannot prove exclusive read/write; hold mode is not read_old"
                    } else {
                        "cannot prove exclusive read/write; hold mode is not read_new"
                    },
                ));
            }
        }

        let clk = self.clock.pin;
        let run = self.clock.reset.map_or(HIGH, |r| logic.invert(r));
        let request = logic.and(re, run);
        let writing = logic.and(we, run);
        let (read_enable, write_enable) = if has_spare_address(m.depth) {
            let readable = in_bounds(logic, ra, m.depth);
            let writable = in_bounds(logic, wa, m.depth);
            (logic.and(request, readable), logic.and(writing, writable))
        } else {
            (request, writing)
        };
        if self.shape.mode == PortMode::CollisionUndefined
            && !logic.exclusive(read_enable, write_enable)
        {
            // The collision unit is the whole write word, not the lane.
            // Test accepted requests before address expansion and before
            // encoding physical polarities. Even a zero mask may collide.
            let same_word = binary(logic, Bin::Eq, ra, wa)[0];
            let reading_here = logic.and(read_enable, same_word);
            if !logic.exclusive(reading_here, write_enable) {
                return Err(failure(
                    m,
                    "cannot exclude same-word collision: split port does not guarantee a read value",
                ));
            }
        }
        if let Some(q) = self.valid {
            // An invalid request clears the visible word at the edge;
            // no request holds it even if the address has since changed.
            let next = logic.choose(request, read_enable, q);
            self.clock
                .sample(logic, format!("{}$valid", m.name), next, q, LOW);
        }
        let write_pin = if self.shape.write_high {
            write_enable
        } else {
            logic.invert(write_enable)
        };
        let mask = self.shape.mask_high.map(|active_high| {
            let mut bits = write
                .mask
                .map_or_else(|| vec![HIGH; m.width], |id| values[id].clone());
            if !active_high {
                for bit in &mut bits {
                    *bit = logic.invert(*bit);
                }
            }
            (if active_high { "M" } else { "N" }, bits)
        });

        let mut narrow_address = Vec::new();
        let read_address = if let Some(lane) = self.lane {
            let bits = (self.shape.width / self.shape.read_width).ilog2() as usize;
            if values[lane].len() != bits {
                return Err(failure(
                    m,
                    "narrow read selector input unavailable in this cover",
                ));
            }
            narrow_address.reserve(bits + ra.len());
            narrow_address.extend_from_slice(&values[lane]);
            // A one-row memory's logical address is still checked above,
            // but there is no row bit in the physical narrow address.
            if m.depth > 1 {
                narrow_address.extend_from_slice(ra);
            }
            &narrow_address
        } else {
            ra
        };
        let width = self.shape.width;
        let mut captured = HashMap::new();
        let first = logic.cells.len();
        for (bank, outputs) in self.raw.chunks_exact(self.shape.read_width).enumerate() {
            let offset = bank * width;
            let range = offset..offset + width;
            let mut cell = Cell {
                name: if width == m.width {
                    m.name.clone()
                } else {
                    format!("{}$bank{bank}", m.name)
                },
                kind: self.kind.clone(),
                inputs: bus("D", &values[write.data][range.clone()]).collect(),
                outputs: bus("Q", outputs).collect(),
                params: m
                    .initial
                    .as_deref()
                    .unwrap_or_default()
                    .iter()
                    .flat_map(|word| range.clone().map(move |i| u8::from(word.bit(i as u64))))
                    .collect(),
            };
            let pins = &mut cell.inputs;
            pins.insert("WE".into(), write_pin);
            if let Some((prefix, bits)) = &mask {
                pins.extend(bus(prefix, &bits[range]));
            }
            if self.shape.mode == PortMode::SharedHold {
                pins.insert("CLK".into(), clk);
                pins.insert("EN".into(), logic.or(read_enable, write_enable));
                pins.extend(bus("A", ra));
            } else {
                pins.extend(bus("W", wa));
                if self.shape.mode == PortMode::FallingWrite {
                    // Capture the whole accepted transaction. The write
                    // address and enable are common to all width slices.
                    for (pin, net) in pins.iter_mut() {
                        if *net > HIGH {
                            if let Some(&q) = captured.get(pin) {
                                *net = q;
                                continue;
                            }
                            let q = logic.net();
                            logic.dff(format!("{}$write${pin}", cell.name), clk, *net, q, false);
                            *net = q;
                            if pin.starts_with('W') {
                                captured.insert(pin.clone(), q);
                            }
                        }
                    }
                }
                pins.insert("RCLK".into(), clk);
                pins.insert("WCLK".into(), clk);
                pins.insert("RE".into(), read_enable);
                pins.extend(bus("R", read_address));
            }
            logic.cells.push(cell);
        }
        // Analyze effective requests, after reset and bounds qualification.
        if self.shape.mode == PortMode::SharedHold {
            if let Some((enable, direction)) =
                logic.shared_controls(read_enable, write_enable, self.shape.write_high)
            {
                return Ok(Some(Direct {
                    banks: first..logic.cells.len(),
                    enable,
                    direction,
                }));
            }
        }
        Ok(None)
    }
}

fn has_spare_address(depth: usize) -> bool {
    depth == 1 || !depth.is_power_of_two()
}

fn in_bounds(logic: &mut Network, address: &[Net], depth: usize) -> Net {
    let limit: Word = (0..address.len()).map(|i| (depth >> i) & 1).collect();
    binary(logic, Bin::Lt, address, &limit)[0]
}

fn failure(m: &Memory, why: &str) -> String {
    format!(
        "{}:{}: {} ({}x{}): {why}",
        m.source, m.at.line, m.name, m.depth, m.width
    )
}
