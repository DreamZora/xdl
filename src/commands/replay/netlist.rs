//! Read the Yosys interface once for both mapping audits and physical pin checks.
use super::contract::{indexed, object, Plan};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
pub(crate) struct Netlist {
    #[serde(deserialize_with = "indexed")]
    pub modules: BTreeMap<String, Module>,
}

#[derive(Deserialize)]
pub(crate) struct Module {
    #[serde(deserialize_with = "indexed")]
    pub ports: BTreeMap<String, Port>,
    #[serde(deserialize_with = "indexed")]
    pub cells: BTreeMap<String, Cell>,
    #[serde(default, deserialize_with = "indexed")]
    pub attributes: BTreeMap<String, String>,
}

#[derive(Deserialize)]
pub(crate) struct Port {
    pub direction: String,
    pub bits: Vec<Value>,
    #[serde(default)]
    pub offset: i64,
    #[serde(default)]
    pub upto: i64,
}

#[derive(Deserialize)]
pub(crate) struct Cell {
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(deserialize_with = "indexed")]
    pub connections: BTreeMap<String, Vec<Value>>,
    #[serde(default, deserialize_with = "indexed")]
    pub parameters: BTreeMap<String, String>,
    #[serde(default, deserialize_with = "indexed")]
    pub attributes: BTreeMap<String, String>,
    #[serde(default, deserialize_with = "indexed")]
    pub port_directions: BTreeMap<String, String>,
}

impl Netlist {
    pub(crate) fn parse(raw: &[u8]) -> Result<Self, String> {
        object(raw)
    }

    pub(crate) fn module(&self, top: &str) -> Result<&Module, String> {
        self.modules
            .get(top)
            .ok_or_else(|| format!("missing module: {top}"))
    }

    pub(super) fn inspect(&self, plan: &Plan) -> Result<Value, String> {
        let top = self.module(&plan.top)?;
        if top.ports.len() != plan.inputs.len() + plan.outputs.len() {
            return Err("port inventory mismatch".into());
        }
        for (direction, ports) in [("input", &plan.inputs), ("output", &plan.outputs)] {
            for (name, width) in ports {
                if !top.ports.get(name).is_some_and(|p| {
                    p.direction == direction
                        && p.bits.len() == *width
                        && p.offset == 0
                        && p.upto == 0
                }) {
                    return Err(format!("port mismatch: {name}"));
                }
            }
        }
        let mut counts = BTreeMap::new();
        for cell in top.cells.values() {
            *counts.entry(cell.kind.clone()).or_default() += 1usize;
        }
        if counts != plan.cells {
            return Err(format!("mapped cell inventory mismatch: {counts:?}"));
        }
        let mut seen = BTreeSet::new();
        let mut wrong = Vec::new();
        for pair in &plan.links {
            let a = top.endpoint(&pair[0])?;
            let b = top.endpoint(&pair[1])?;
            if a.name == b.name || a.bits.len() != b.bits.len() {
                return Err(format!("invalid or unequal endpoints {pair:?}"));
            }
            for i in 0..a.bits.len() {
                let mut key = [(a.name, a.index + i), (b.name, b.index + i)];
                key.sort_unstable();
                if !seen.insert(key) {
                    return Err(format!("duplicate link {pair:?}"));
                }
            }
            // Equal constants do not establish a physical wire between pins.
            if a.bits != b.bits || a.bits.iter().any(|b| !b.is_u64()) {
                wrong.push(pair);
            }
        }
        let status = if !wrong.is_empty() {
            "failed"
        } else if seen.is_empty() {
            "not_run"
        } else {
            "passed"
        };
        Ok(json!({"checked":plan.links.len(),"mismatches":wrong,"status":status}))
    }

    // Compare every pin, including unused outputs, on each parameter specialization.
    pub(super) fn check_models(&self, top: &str, raw: &[u8]) -> Result<(), String> {
        let expanded = Self::parse(raw)?;
        let mut remaining = BTreeMap::new();
        for cell in self.module(top)?.cells.values() {
            if self.modules.contains_key(&cell.kind) {
                *remaining.entry(&cell.kind).or_insert(0usize) += 1;
            }
        }
        for cell in expanded.module(top)?.cells.values() {
            let Some(model) = expanded.modules.get(&cell.kind) else {
                continue;
            };
            let original = model.attributes.get("hdlname").unwrap_or(&cell.kind);
            let Some(count) = remaining.get_mut(original) else {
                return Err(format!("unexpected model: {original}"));
            };
            if model.interface() != self.module(original)?.interface() {
                return Err(format!("model interface mismatch: {original}"));
            }
            *count = count
                .checked_sub(1)
                .ok_or("model instance inventory changed")?;
        }
        if remaining.values().any(|n| *n != 0) {
            return Err("model instance inventory changed".into());
        }
        Ok(())
    }
}

struct Endpoint<'a> {
    name: (&'a str, &'a str),
    index: usize,
    bits: &'a [Value],
}

impl Module {
    fn interface(&self) -> BTreeMap<&str, (&str, usize, i64, i64)> {
        self.ports
            .iter()
            .map(|(name, p)| {
                (
                    name.as_str(),
                    (p.direction.as_str(), p.bits.len(), p.offset, p.upto),
                )
            })
            .collect()
    }

    // A physical instance may itself contain dots. Only the final component
    // names a pin and an optional zero-based position counted from the LSB.
    fn endpoint<'a>(&'a self, name: &'a str) -> Result<Endpoint<'a>, String> {
        let bad = || format!("bad endpoint {name}");
        let (parent, label) = name.rsplit_once('.').unwrap_or(("", name));
        let (pin, index) = if let Some((pin, suffix)) = label.split_once('[') {
            let digits = suffix.strip_suffix(']').ok_or_else(bad)?;
            let index = digits.parse::<usize>().map_err(|_| bad())?;
            if digits != index.to_string() {
                return Err(bad());
            }
            (pin, Some(index))
        } else {
            (label, None)
        };
        if name.starts_with('.')
            || pin.is_empty()
            || !matches!(pin.as_bytes()[0], b'a'..=b'z' | b'A'..=b'Z' | b'_')
            || !pin
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'$')
        {
            return Err(bad());
        }
        let bits = if parent.is_empty() {
            &self
                .ports
                .get(pin)
                .ok_or_else(|| format!("unknown port {name}"))?
                .bits
        } else {
            self.cells
                .get(parent)
                .and_then(|c| c.connections.get(pin))
                .ok_or_else(|| format!("unknown pin {name}"))?
        };
        if bits.is_empty() {
            return Err(format!("unconnected pin {name}"));
        }
        let bits = if let Some(pos) = index {
            std::slice::from_ref(
                bits.get(pos)
                    .ok_or_else(|| format!("invalid position {name}"))?,
            )
        } else {
            bits.as_slice()
        };
        Ok(Endpoint {
            name: (parent, pin),
            index: index.unwrap_or_default(),
            bits,
        })
    }
}
