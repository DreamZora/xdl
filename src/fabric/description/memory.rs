//! A synchronous array has one write port, one registered read result,
//! and an explicit bit map for the contents, not the output register.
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
}

/// The normalized key encodes only interchangeable physical behaviors.
/// Pin spelling, site coordinates and image order are local to the site.
#[derive(Clone, Copy)]
pub(in crate::fabric) struct Shape {
    pub mode: PortMode,
    pub width: usize,
    pub write_high: bool,
    pub mask_high: Option<bool>,
}

impl Shape {
    pub fn kind(self, depth: usize) -> String {
        let mode = match self.mode {
            PortMode::ReadOld => "old",
            PortMode::ReadNew => "new",
            PortMode::FallingWrite => "fall",
            PortMode::SharedHold => "hold",
        };
        let polarity = |high| if high { "high" } else { "low" };
        format!(
            "ram_{mode}_{depth}x{}:we-{}:mask-{}",
            self.width,
            polarity(self.write_high),
            self.mask_high.map_or("none", polarity)
        )
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Memory {
    depth: usize,
    width: usize,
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
#[serde(deny_unknown_fields)]
struct Initialization {
    start: Option<u32>,
    offsets: Option<Vec<u32>>,
    #[serde(default)]
    invert: bool,
}

impl Initialization {
    fn fields(&self, count: usize) -> Result<Vec<Field>, String> {
        let field = |offset| Field {
            offset,
            invert: self.invert,
        };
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
        budget.charge(count)?;
        let address_bits = (self.depth - 1).max(1).ilog2() as usize + 1;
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
                bus(ports, "A", address, address_bits)?;
            }
            (
                Ports::Split {
                    read_clock,
                    write_clock,
                    read_address,
                    write_address,
                    read_enable,
                },
                PortMode::ReadOld | PortMode::ReadNew | PortMode::FallingWrite,
            ) => {
                ports.insert("RCLK".into(), read_clock.clone());
                ports.insert("WCLK".into(), write_clock.clone());
                ports.insert("RE".into(), read_enable.clone());
                bus(ports, "R", read_address, address_bits)?;
                bus(ports, "W", write_address, address_bits)?;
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
        bus(ports, "Q", &self.output, self.width)?;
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
            write_high: self.write_active_high,
            mask_high: self.mask.as_ref().map(|m| m.active_high),
        };
        Ok((shape.kind(self.depth), self.init.fields(count)?))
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
