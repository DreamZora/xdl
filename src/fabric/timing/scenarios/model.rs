//! Device facts are keyed by mode and physical terminal. Logical names only
//! occur at the boundary to the normalized circuit and route graph.
use super::super::{is_clock, ram, register, word_logic, CellDelays, Device, Wire};
use super::network::{Event, Network};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

/// Retain the existing pair on the wire. One-sided measurements must name
/// the observed bound: a single positional value cannot tell us which one.
#[derive(Debug, Clone, Copy, Deserialize, Serialize)]
#[serde(
    untagged,
    deny_unknown_fields,
    expecting = "a [min, max] delay pair or one named min or max in ps"
)]
pub(super) enum Range {
    Both([u32; 2]),
    Early { min: u32 },
    Late { max: u32 },
}

/// Only an output pad may share a measured register launch arc.
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(
    untagged,
    deny_unknown_fields,
    expecting = "a [min, max] delay pair, one named min or max in ps, or an included_in_tcq pad reference"
)]
pub(super) enum Comb {
    Delay(Range),
    Pad { included_in_tcq: String },
}

impl Comb {
    pub fn delay(&self) -> Option<&Range> {
        match self {
            Self::Delay(value) => Some(value),
            Self::Pad { .. } => None,
        }
    }
}

/// Explicit board constraints; device tables may not decide project timing.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct ClockPlan {
    #[serde(default, deserialize_with = "crate::fabric::unique_pins")]
    pub(super) releases: BTreeMap<String, Release>,
    #[serde(default, deserialize_with = "crate::fabric::unique_pins")]
    pub(super) references_hz: BTreeMap<String, u64>,
    #[serde(default, deserialize_with = "crate::fabric::unique_pins")]
    pub(super) events: BTreeMap<String, Vec<Event>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Release {
    pub clock: String,
    pub rising: bool,
    pub min_ps: i64,
    pub max_ps: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scenarios {
    pub(super) source: String,
    pub(super) hold_scale_ps: u32,
    pub(super) pulse_scale_ps: u32,
    pub(super) corners: BTreeMap<String, Corner>,
    pub(super) network: Option<Network>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub(super) struct Corner {
    pub switches: BTreeMap<String, Range>,
    pub cells: BTreeMap<String, Delays>,
    pub clock_edges: Vec<ClockEdge>,
}

/// A switch's edge-specific delay replaces only the matching transition.
/// A configuration bit is a static physical condition, not a runtime enable.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ClockEdge {
    pub switch: String,
    pub rising: bool,
    pub bit: u32,
    pub value: bool,
    pub delay_ps: Range,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub(super) struct Delays {
    pub comb: BTreeMap<String, BTreeMap<String, Comb>>,
    pub tcq: BTreeMap<String, Range>,
    pub setup: BTreeMap<String, i32>,
    pub hold: BTreeMap<String, i32>,
    pub recovery: BTreeMap<String, i32>,
    pub removal: BTreeMap<String, i32>,
    /// Complete minimum clock-to-clock interval of a hard feedback path.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub feedback_period_ps: Option<u32>,
    /// [minimum high width, minimum low width].
    pub pulse: BTreeMap<String, [u32; 2]>,
}

#[derive(Deserialize)]
pub(super) struct Bindings {
    pub modes: BTreeMap<String, Mode>,
    pub sites: Vec<Site>,
    pub switches: Vec<Switch>,
    pub scenarios: Option<Scenarios>,
    pub clock_plan: Option<ClockPlan>,
    #[serde(default)]
    pub regions: Vec<String>,
}

#[derive(Deserialize)]
pub(super) struct Site {
    pub mode: String,
    pub region: Option<String>,
}

#[derive(Deserialize)]
pub(super) struct Switch {
    pub name: String,
    pub from: Wire,
    pub index: usize,
    pub to: Wire,
}

#[derive(Deserialize)]
pub(super) struct Mode {
    pub kind: String,
    pub ports: BTreeMap<String, String>,
    pub timing: CellDelays,
    #[serde(skip)]
    pub adder_arcs: BTreeMap<String, BTreeSet<String>>,
}

impl Bindings {
    pub fn read(raw: &Value) -> Result<Self, String> {
        let mut bindings = Self::deserialize(raw).map_err(|e| format!("timing bindings: {e}"))?;
        // Take the union of physical paths once per mode, not the union of
        // delay values: a missing bound cannot borrow another corner's value.
        if let Some(model) = &bindings.scenarios {
            for corner in model.corners.values() {
                for (name, delays) in &corner.cells {
                    let Some(mode) = bindings
                        .modes
                        .get_mut(name)
                        .filter(|m| m.kind.starts_with("adder:"))
                    else {
                        continue;
                    };
                    for (from, outputs) in &delays.comb {
                        mode.adder_arcs
                            .entry(from.clone())
                            .or_default()
                            .extend(outputs.keys().cloned());
                    }
                }
            }
        }
        Ok(bindings)
    }
}

impl Mode {
    pub fn accumulates(&self) -> bool {
        self.kind.starts_with("clocked_product:")
            && self.kind.split('+').any(|field| field == "feedback")
    }

    pub fn physical<'a>(&'a self, pin: &'a str) -> &'a str {
        if pin == "PAD" {
            pin
        } else {
            &self.ports[pin]
        }
    }
}

fn propagation(at: &str, delay: Range) -> Result<(), String> {
    match delay {
        Range::Both(pair) if pair[0] == 0 || pair[0] > pair[1] => {
            Err(format!("{at}: expected 0 < min <= max in ps, got {pair:?}"))
        }
        Range::Early { min: 0 } | Range::Late { max: 0 } => {
            Err(format!("{at}: expected a positive propagation delay in ps"))
        }
        _ => Ok(()),
    }
}

impl Delays {
    fn validate(&self, at: &str, mode: &Mode, bindings: &Bindings) -> Result<(), String> {
        if let Some(required) = self.feedback_period_ps {
            if !mode.accumulates() || required == 0 {
                return Err(format!(
                    "{at}: feedback_period_ps requires a feedback register and a positive period"
                ));
            }
        }
        let port = |pin: &str, role: &str| {
            let valid = if ram(&mode.kind) || mode.kind.starts_with("clocked_product:") {
                mode.ports.iter().any(|(terminal, physical)| {
                    physical == pin
                        && match role {
                            "Q" => terminal.starts_with('Q'),
                            "CLK" => is_clock(terminal),
                            "D" => !is_clock(terminal) && !terminal.starts_with('Q'),
                            _ => false,
                        }
                })
            } else if crate::fabric::discrete_register(&mode.kind) && role == "D" {
                ["D", "EN", "SRST"]
                    .iter()
                    .any(|&key| mode.ports.get(key).is_some_and(|p| p == pin))
            } else {
                register(&mode.kind) && mode.ports.get(role).is_some_and(|p| p == pin)
            };
            if valid {
                Ok(())
            } else {
                Err(format!("{at}: invalid {role} timing pin {pin}"))
            }
        };
        for (pin, delay) in &self.tcq {
            port(pin, "Q")?;
            propagation(&format!("{at}.{pin}"), *delay)?;
        }
        for pin in self.setup.keys().chain(self.hold.keys()) {
            if crate::fabric::SAMPLED.contains(&mode.kind.as_str()) {
                if !mode
                    .ports
                    .iter()
                    .any(|(input, physical)| input.starts_with('I') && physical == pin)
                {
                    return Err(format!("{at}: invalid registered input timing pin {pin}"));
                }
            } else {
                port(pin, "D")?;
            }
        }
        for pin in self.recovery.keys().chain(self.removal.keys()) {
            port(pin, "ARST")?;
        }
        for pin in self.pulse.keys() {
            port(pin, "CLK")?;
        }
        for (from, outputs) in &self.comb {
            let valid = match mode.kind.as_str() {
                "output" => from == mode.physical("I"),
                "clock" | "input" => from == "PAD",
                kind if register(kind) || ram(kind) => false,
                kind if word_logic(kind) => mode
                    .ports
                    .iter()
                    .any(|(pin, name)| !pin.starts_with('Q') && name == from),
                _ => mode
                    .ports
                    .iter()
                    .any(|(p, name)| p.starts_with('I') && name == from),
            };
            if !valid || outputs.is_empty() {
                return Err(format!("{at}: invalid combinational source {from}"));
            }
            for (to, delay) in outputs {
                let valid_output = match mode.kind.as_str() {
                    "output" => to == "PAD",
                    kind if word_logic(kind) => mode
                        .ports
                        .iter()
                        .any(|(pin, name)| pin.starts_with('Q') && name == to),
                    _ => to == mode.physical("O"),
                };
                if !valid_output {
                    return Err(format!("{at}: invalid combinational destination {to}"));
                }
                match delay {
                    Comb::Delay(value) => propagation(&format!("{at}.{from}->{to}"), *value)?,
                    Comb::Pad { included_in_tcq } => {
                        if mode.kind != "output"
                            || !bindings.modes.get(included_in_tcq).is_some_and(|owner| {
                                register(&owner.kind) && owner.ports.contains_key("Q")
                            })
                        {
                            return Err(format!("{at}.{from}->{to}: included_in_tcq requires an output pad and a register mode with Q: {included_in_tcq}"));
                        }
                    }
                }
            }
        }
        Ok(())
    }
}

impl Scenarios {
    /// Validate names and units at device preparation. Missing measurements
    /// remain representable and are reported at the loads that require them.
    pub fn validate(&self, device: &Device, bindings: &Value) -> Result<(), String> {
        self.check(device, &Bindings::read(bindings)?, bindings)
    }

    pub(super) fn check(
        &self,
        device: &Device,
        bindings: &Bindings,
        raw: &Value,
    ) -> Result<(), String> {
        if self.source.trim().is_empty() || self.corners.is_empty() {
            return Err("timing scenarios require a source and at least one corner".into());
        }
        if self.hold_scale_ps == 0 || self.pulse_scale_ps == 0 {
            return Err("hold_scale_ps and pulse_scale_ps must be positive".into());
        }
        let names: BTreeSet<_> = bindings.switches.iter().map(|s| s.name.as_str()).collect();
        if let Some(network) = &self.network {
            network.validate(device, bindings, &names, raw)?;
        }
        for (name, corner) in &self.corners {
            if name.trim().is_empty() {
                return Err("empty timing corner name".into());
            }
            let switch = |id: &str, delay| {
                if !names.contains(id) {
                    return Err(format!("{name}: unknown timing switch {id}"));
                }
                propagation(&format!("{name}.{id}"), delay)
            };
            for (id, delay) in &corner.switches {
                switch(id, *delay)?;
            }
            let mut conditions = BTreeMap::new();
            let mut assigned = BTreeSet::new();
            for edge in &corner.clock_edges {
                switch(&edge.switch, edge.delay_ps)?;
                if edge.bit >= device.bits {
                    return Err(format!(
                        "{name}: clock condition bit {} out of range",
                        edge.bit
                    ));
                }
                let key = (&edge.switch, edge.rising);
                if *conditions.entry(key).or_insert(edge.bit) != edge.bit
                    || !assigned.insert((key, edge.value))
                {
                    return Err(format!(
                        "{name}: overlapping clock edge conditions on {}",
                        edge.switch
                    ));
                }
            }
            for (mode, delays) in &corner.cells {
                let ports = bindings
                    .modes
                    .get(mode)
                    .ok_or_else(|| format!("{name}: unknown timing mode {mode}"))?;
                delays.validate(&format!("{name}.{mode}"), ports, bindings)?;
            }
        }
        Ok(())
    }
}
