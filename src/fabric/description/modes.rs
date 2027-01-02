//! Only this boundary knows both author pin names and logical cell roles.
use super::adder::Adder;
use super::logic::{self, Budget, Field, Node};
use super::memory::Memory;
use super::products::Product;
use super::{check_name, timing};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Arc {
    kind: String,
    from: String,
    to: String,
    delay_ps: i64,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Reset {
    pin: String,
    active_high: bool,
    value: bool,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Enable {
    pin: String,
    active_high: bool,
}

#[derive(Deserialize, Serialize)]
#[serde(tag = "role", rename_all = "lowercase", deny_unknown_fields)]
pub(super) enum Mode {
    Input {
        output: String,
        #[serde(default)]
        arcs: Vec<Arc>,
    },
    Clock {
        output: String,
        #[serde(default)]
        arcs: Vec<Arc>,
    },
    Output {
        input: String,
        #[serde(default)]
        arcs: Vec<Arc>,
    },
    Register {
        input: String,
        clock: String,
        output: String,
        edge: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        async_reset: Option<Reset>,
        #[serde(skip_serializing_if = "Option::is_none")]
        sync_reset: Option<Reset>,
        #[serde(skip_serializing_if = "Option::is_none")]
        enable: Option<Enable>,
        #[serde(skip_serializing_if = "Option::is_none")]
        priority: Option<String>,
        #[serde(default)]
        arcs: Vec<Arc>,
    },
    Logic {
        inputs: Vec<String>,
        output: String,
        nodes: Vec<Node>,
        result: String,
        #[serde(default)]
        arcs: Vec<Arc>,
    },
    #[serde(rename = "table_tree")]
    TableTree {
        inputs: Vec<String>,
        output: String,
        nodes: Vec<Node>,
        result: String,
        #[serde(default)]
        arcs: Vec<Arc>,
    },
    #[serde(rename = "registered_table")]
    RegisteredTable {
        inputs: Vec<String>,
        output: String,
        clock: String,
        edge: String,
        nodes: Vec<Node>,
        result: String,
        #[serde(default)]
        arcs: Vec<Arc>,
    },
    Product(Product),
    Adder(Adder),
    Memory(Box<Memory>),
    Fixed {
        inputs: Vec<String>,
        output: String,
        truth: String,
        #[serde(default)]
        arcs: Vec<Arc>,
    },
}

pub(super) struct Compiled {
    pub kind: String,
    /// Logical to physical. The external PAD endpoint is not a fabric wire.
    pub ports: BTreeMap<String, String>,
    pub fields: Vec<Field>,
    pub timing: timing::CellDelays,
    pub pad: bool,
    pub rows: usize,
}

impl Mode {
    pub fn compile(
        &self,
        budget: &mut Budget,
        has_source: bool,
        alias: &dyn Fn(u32) -> String,
    ) -> Result<Compiled, String> {
        let mut ports = BTreeMap::<String, String>::new();
        let mut fields = Vec::new();
        let mut rows = 0;
        let pad = matches!(
            self,
            Self::Input { .. } | Self::Output { .. } | Self::Clock { .. }
        );
        let (kind, arcs) = match self {
            Self::Input { output, arcs } | Self::Clock { output, arcs } => {
                ports.insert("O".into(), output.clone());
                let kind = if matches!(self, Self::Clock { .. }) {
                    "clock"
                } else {
                    "input"
                };
                (kind.to_owned(), arcs)
            }
            Self::Output { input, arcs } => {
                ports.insert("I".into(), input.clone());
                ("output".into(), arcs)
            }
            Self::Register {
                input,
                clock,
                output,
                edge,
                async_reset,
                sync_reset,
                enable,
                priority,
                arcs,
            } => {
                let falling = falling(edge)?;
                ports.insert("CLK".into(), clock.clone());
                ports.insert("D".into(), input.clone());
                ports.insert("Q".into(), output.clone());
                if async_reset.is_some() && sync_reset.is_some() {
                    return Err("register cannot combine async_reset and sync_reset".into());
                }
                let asynchronous = async_reset.is_some();
                let control = async_reset.as_ref().or(sync_reset.as_ref()).map(|reset| {
                    let pin = if asynchronous { "ARST" } else { "SRST" };
                    ports.insert(pin.into(), reset.pin.clone());
                    crate::fabric::ResetControl {
                        asynchronous,
                        active_high: reset.active_high,
                        value: reset.value,
                    }
                });
                let gate = enable.as_ref().map(|en| {
                    ports.insert("EN".into(), en.pin.clone());
                    en.active_high
                });
                if control.is_some() && gate.is_some() {
                    if priority.as_deref() != Some("reset") {
                        return Err("enable with reset requires priority=\"reset\"".into());
                    }
                } else if priority.is_some() {
                    return Err("priority requires both enable and reset".into());
                }
                (crate::fabric::register_kind(falling, control, gate), arcs)
            }
            Self::TableTree {
                inputs,
                output,
                nodes,
                result,
                arcs,
            } => {
                let (kind, tables) =
                    super::tree::lower(inputs, output, nodes, result, &mut ports, budget, alias)?;
                fields = tables;
                rows = fields.len();
                (kind, arcs)
            }
            Self::RegisteredTable {
                inputs,
                output,
                clock,
                edge,
                nodes,
                arcs,
                ..
            } => {
                let falling = falling(edge)?;
                if nodes.iter().any(|node| node.name() == clock) {
                    return Err(format!("local name conflicts with clock {clock:?}"));
                }
                for (i, input) in inputs.iter().enumerate() {
                    ports.insert(format!("I{i}"), input.clone());
                }
                ports.insert("CLK".into(), clock.clone());
                ports.insert("Q".into(), output.clone());
                (crate::fabric::SAMPLED[usize::from(falling)].into(), arcs)
            }
            Self::Memory(memory) => {
                let (kind, init) = memory.bind(&mut ports, budget)?;
                fields = init;
                rows = fields.len();
                (kind, &memory.arcs)
            }
            Self::Product(product) => (product.bind(&mut ports)?, &product.arcs),
            Self::Adder(adder) => (adder.bind(&mut ports)?, &adder.arcs),
            Self::Logic {
                inputs,
                output,
                arcs,
                ..
            }
            | Self::Fixed {
                inputs,
                output,
                arcs,
                ..
            } => {
                let kind = if let Self::Fixed { truth, .. } = self {
                    let count = logic::rows(inputs.len())?;
                    if truth.len() != count || !truth.bytes().all(|b| matches!(b, b'0' | b'1')) {
                        return Err(format!("truth must contain {count} binary rows"));
                    }
                    budget.charge(count)?;
                    rows = count;
                    format!("truth:{truth}")
                } else {
                    "lut".into()
                };
                ports.insert("O".into(), output.clone());
                for (i, input) in inputs.iter().enumerate() {
                    ports.insert(format!("I{i}"), input.clone());
                }
                (kind, arcs)
            }
        };

        let mut roles = BTreeMap::new();
        if pad {
            roles.insert("PAD", "PAD");
        }
        for (role, name) in &ports {
            check_name("physical pin", name)?;
            if roles.insert(name.as_str(), role.as_str()).is_some() {
                return Err(format!("duplicate pin {name:?}"));
            }
        }
        if let Self::Logic {
            inputs,
            output,
            nodes,
            result,
            ..
        }
        | Self::RegisteredTable {
            inputs,
            output,
            nodes,
            result,
            ..
        } = self
        {
            fields = logic::lower(inputs, output, nodes, result, budget, alias)?;
            rows = fields.len();
        }
        if !arcs.is_empty() && !has_source {
            return Err("arcs require timing_source".into());
        }
        let mut timing = timing::CellDelays::default();
        for arc in arcs {
            arc.add(self, &roles, &mut timing)
                .map_err(|e| format!("{} {} -> {}: {e}", arc.kind, arc.from, arc.to))?;
        }
        Ok(Compiled {
            kind,
            ports,
            fields,
            timing,
            pad,
            rows,
        })
    }
}

fn falling(edge: &str) -> Result<bool, String> {
    match edge {
        "rising" => Ok(false),
        "falling" => Ok(true),
        _ => Err(format!(
            "unsupported register edge {edge:?}; expected rising or falling"
        )),
    }
}

impl Arc {
    fn add(
        &self,
        role: &Mode,
        roles: &BTreeMap<&str, &str>,
        table: &mut timing::CellDelays,
    ) -> Result<(), String> {
        let pin = |name: &str| {
            roles
                .get(name)
                .copied()
                .ok_or_else(|| format!("unknown timing pin {name:?}"))
        };
        let from = pin(&self.from)?;
        let to = pin(&self.to)?;
        let propagation = || {
            u32::try_from(self.delay_ps)
                .ok()
                .filter(|&ps| ps > 0)
                .ok_or("expected positive propagation delay_ps")
        };
        let duplicate = match (self.kind.as_str(), role, from, to) {
            ("setup", Mode::Memory(memory), _, _)
                if !from.starts_with('Q') && memory.clock(from) == Some(to) =>
            {
                let ps = i32::try_from(self.delay_ps).map_err(|_| "setup delay_ps out of range")?;
                table.setup.insert(from.into(), ps).is_some()
            }
            ("tcq", Mode::Memory(memory), _, _)
                if to.starts_with('Q') && memory.clock(to) == Some(from) =>
            {
                table.tcq.insert(to.into(), propagation()?).is_some()
            }
            ("setup", Mode::RegisteredTable { .. }, _, "CLK") if from.starts_with('I') => {
                let ps = i32::try_from(self.delay_ps).map_err(|_| "setup delay_ps out of range")?;
                table.setup.insert(from.into(), ps).is_some()
            }
            ("setup", Mode::Register { .. }, "D" | "EN" | "SRST", "CLK") => {
                let ps = i32::try_from(self.delay_ps).map_err(|_| "setup delay_ps out of range")?;
                table.setup.insert(from.into(), ps).is_some()
            }
            ("tcq", Mode::Register { .. } | Mode::RegisteredTable { .. }, "CLK", "Q") => {
                table.tcq.insert(to.into(), propagation()?).is_some()
            }
            ("comb", Mode::Input { .. } | Mode::Clock { .. }, "PAD", "O")
            | ("comb", Mode::Output { .. }, "I", "PAD") => table
                .comb
                .entry(from.into())
                .or_default()
                .insert(to.into(), propagation()?)
                .is_some(),
            ("setup", Mode::Product(mode), _, "CLK")
                if mode.clocked() && from != "CLK" && !from.starts_with('Q') =>
            {
                let ps = i32::try_from(self.delay_ps).map_err(|_| "setup delay_ps out of range")?;
                table.setup.insert(from.into(), ps).is_some()
            }
            ("tcq", Mode::Product(mode), "CLK", _) if mode.clocked() && to.starts_with('Q') => {
                table.tcq.insert(to.into(), propagation()?).is_some()
            }
            ("comb", Mode::Product(_) | Mode::Adder(_), _, _)
                if !matches!(role, Mode::Product(m) if m.clocked())
                    && !from.starts_with('Q')
                    && to.starts_with('Q') =>
            {
                table
                    .comb
                    .entry(from.into())
                    .or_default()
                    .insert(to.into(), propagation()?)
                    .is_some()
            }
            ("comb", Mode::Logic { .. } | Mode::Fixed { .. } | Mode::TableTree { .. }, _, "O")
                if from != "O" =>
            {
                table
                    .comb
                    .entry(from.into())
                    .or_default()
                    .insert(to.into(), propagation()?)
                    .is_some()
            }
            _ => return Err(format!("incompatible timing role {from} -> {to}")),
        };
        if duplicate {
            return Err("duplicate timing arc".into());
        }
        Ok(())
    }
}
