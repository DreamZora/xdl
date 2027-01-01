//! A synchronous array has one write port, one registered read result,
//! and a power-up contract for its contents, not the output register.
use super::logic::{Budget, Field};
use super::modes::Arc;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};

#[derive(Clone, Copy, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub(in crate::fabric) enum PortMode {
    ReadOld,
    ReadNew,
    FallingWrite,
    SharedHold,
    CollisionUndefined,
}

/// The normalized key encodes only interchangeable physical behaviors.
/// Pin spelling, site coordinates and image order are local to the site.
#[derive(Clone, Copy)]
pub(in crate::fabric) struct Shape {
    pub mode: PortMode,
    pub width: usize,
    pub read_width: usize,
    pub write_high: bool,
    pub mask_high: Option<bool>,
    pub initialized: bool,
}

impl Shape {
    pub fn kind(self, depth: usize) -> String {
        let mode = match self.mode {
            PortMode::ReadOld => "old",
            PortMode::ReadNew => "new",
            PortMode::FallingWrite => "fall",
            PortMode::SharedHold => "hold",
            PortMode::CollisionUndefined => "collision_undefined",
        };
        let polarity = |high| if high { "high" } else { "low" };
        let mut kind = format!(
            "ram_{mode}_{depth}x{}:we-{}:mask-{}",
            self.width,
            polarity(self.write_high),
            self.mask_high.map_or("none", polarity)
        );
        if self.read_width != self.width {
            kind.push_str(&format!(":read-{}", self.read_width));
        }
        if !self.initialized {
            kind.push_str(":power-up-unknown");
        }
        kind
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Memory {
    depth: usize,
    width: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    read_width: Option<usize>,
    behavior: PortMode,
    ports: Ports,
    write_enable: String,
    write_active_high: bool,
    data: Vec<String>,
    output: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    mask: Option<Mask>,
    init: Initialization,
    #[serde(default)]
    pub arcs: Vec<Arc>,
}

#[derive(Deserialize, Serialize)]
#[serde(tag = "type", rename_all = "lowercase", deny_unknown_fields)]
enum Ports {
    Shared {
        clock: String,
        address: Vec<String>,
        enable: String,
    },
    Split {
        read_clock: String,
        write_clock: String,
        read_address: Vec<String>,
        write_address: Vec<String>,
        read_enable: String,
    },
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Mask {
    active_high: bool,
    pins: Vec<String>,
}

#[derive(Deserialize, Serialize)]
#[serde(untagged, deny_unknown_fields)]
enum Initialization {
    Mapped(Fields),
    Unconfigured { power_up: PowerUp },
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum PowerUp {
    Unknown,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Fields {
    start: Option<u32>,
    offsets: Option<Vec<u32>>,
    /// Local offsets repeated over consecutive groups of logical bits.
    #[serde(skip_serializing_if = "Option::is_none")]
    repeat: Option<Vec<u32>>,
    #[serde(default)]
    invert: bool,
}

impl Fields {
    fn fields(&self, count: usize) -> Result<Vec<Field>, String> {
        let field = |offset| Field {
            offset,
            invert: self.invert,
        };
        if let Some(pattern) = &self.repeat {
            let Some(start) = self.start.filter(|_| self.offsets.is_none()) else {
                return Err("init.repeat requires start without offsets".into());
            };
            let size = pattern.len();
            if size == 0 || !count.is_multiple_of(size) {
                return Err(format!(
                    "init.repeat: group size {size} must divide {count} bits"
                ));
            }
            let mut used = vec![false; size];
            for &offset in pattern {
                let Some(slot) = used.get_mut(offset as usize) else {
                    return Err(format!(
                        "init.repeat: offset {offset} outside group of {size}"
                    ));
                };
                if std::mem::replace(slot, true) {
                    return Err(format!("init.repeat: duplicate offset {offset}"));
                }
            }
            start
                .checked_add((count - 1) as u32)
                .ok_or("init: offset overflow")?;
            let mut fields = Vec::with_capacity(count);
            for base in (0..count).step_by(size) {
                fields.extend(
                    pattern
                        .iter()
                        .map(|&offset| field(start + base as u32 + offset)),
                );
            }
            return Ok(fields);
        }
        match (&self.offsets, self.start) {
            (Some(offsets), None) => {
                if offsets.len() != count {
                    return Err(format!(
                        "init: expected {count} offsets, got {}",
                        offsets.len()
                    ));
                }
                let mut used = HashSet::new();
                offsets
                    .iter()
                    .map(|&offset| {
                        if !used.insert(offset) {
                            return Err(format!("init: duplicate offset {offset}"));
                        }
                        Ok(field(offset))
                    })
                    .collect()
            }
            (None, Some(start)) => (0..count as u32)
                .map(|i| {
                    start
                        .checked_add(i)
                        .map(field)
                        .ok_or_else(|| "init: offset overflow".to_owned())
                })
                .collect(),
            _ => Err("init needs exactly one of offsets or start".into()),
        }
    }
}

fn bus(
    ports: &mut BTreeMap<String, String>,
    role: &str,
    pins: &[String],
    count: usize,
) -> Result<(), String> {
    if pins.len() != count {
        return Err(format!(
            "memory {role}: expected {count} pins, got {}",
            pins.len()
        ));
    }
    for (i, pin) in pins.iter().enumerate() {
        ports.insert(format!("{role}{i}"), pin.clone());
    }
    Ok(())
}

impl Memory {
    pub fn bind(
        &self,
        ports: &mut BTreeMap<String, String>,
        budget: &mut Budget,
    ) -> Result<(String, Vec<Field>), String> {
        if self.depth == 0 || self.width == 0 {
            return Err("memory depth and width must be positive".into());
        }
        let count = self
            .width
            .checked_mul(self.depth)
            .ok_or("memory size overflow")?;
        if matches!(self.init, Initialization::Mapped(_)) {
            budget.charge(count)?;
        }
        let read_width = self.read_width.unwrap_or(self.width);
        if read_width == 0
            || !self.width.is_multiple_of(read_width)
            || !(self.width / read_width).is_power_of_two()
        {
            return Err(
                "memory width must be a power-of-two multiple of positive read_width".into(),
            );
        }
        if read_width != self.width
            && !matches!(
                self.behavior,
                PortMode::ReadOld | PortMode::CollisionUndefined
            )
        {
            return Err(
                "narrow read_width requires split read_old or collision_undefined ports".into(),
            );
        }
        let address_bits = |rows: usize| (rows - 1).max(1).ilog2() as usize + 1;
        let write_bits = address_bits(self.depth);
        match (&self.ports, self.behavior) {
            (
                Ports::Shared {
                    clock,
                    address,
                    enable,
                },
                PortMode::SharedHold,
            ) => {
                ports.insert("CLK".into(), clock.clone());
                ports.insert("EN".into(), enable.clone());
                bus(ports, "A", address, write_bits)?;
            }
            (
                Ports::Split {
                    read_clock,
                    write_clock,
                    read_address,
                    write_address,
                    read_enable,
                },
                PortMode::ReadOld
                | PortMode::ReadNew
                | PortMode::FallingWrite
                | PortMode::CollisionUndefined,
            ) => {
                ports.insert("RCLK".into(), read_clock.clone());
                ports.insert("WCLK".into(), write_clock.clone());
                ports.insert("RE".into(), read_enable.clone());
                bus(ports, "R", read_address, address_bits(count / read_width))?;
                bus(ports, "W", write_address, write_bits)?;
            }
            _ => {
                return Err(
                    "only shared_hold uses a shared port; other behaviors require split ports"
                        .into(),
                )
            }
        }
        ports.insert("WE".into(), self.write_enable.clone());
        bus(ports, "D", &self.data, self.width)?;
        bus(ports, "Q", &self.output, read_width)?;
        if let Some(mask) = &self.mask {
            bus(
                ports,
                if mask.active_high { "M" } else { "N" },
                &mask.pins,
                self.width,
            )?;
        }
        let shape = Shape {
            mode: self.behavior,
            width: self.width,
            read_width,
            write_high: self.write_active_high,
            mask_high: self.mask.as_ref().map(|m| m.active_high),
            initialized: matches!(self.init, Initialization::Mapped(_)),
        };
        let fields = match &self.init {
            Initialization::Mapped(map) => map.fields(count)?,
            Initialization::Unconfigured { .. } => Vec::new(),
        };
        Ok((shape.kind(self.depth), fields))
    }

    pub fn clock(&self, pin: &str) -> Option<&'static str> {
        if matches!(pin, "CLK" | "RCLK" | "WCLK") {
            return None;
        }
        Some(match self.ports {
            Ports::Shared { .. } => "CLK",
            Ports::Split { .. } if pin.starts_with(['R', 'Q']) => "RCLK",
            Ports::Split { .. } => "WCLK",
        })
    }
}
