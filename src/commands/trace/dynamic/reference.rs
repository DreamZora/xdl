//! Required updates come only from an independent contract. Do not infer
//! a missed transaction from a repeated value, an output error, or a tag.
use super::{integer, known, mask, read_source, value, Instant, Trace, Visit};
use num_bigint::BigUint;
use num_traits::Zero;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeSet;
use xumi::ir::{Role, Type};
use xumi::sim::ClockAction;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Owner {
    path: String,
    value: Value,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Expected {
    sample: usize,
    path: String,
    action: Option<String>,
    value: Option<Value>,
    address: Option<usize>,
    mask: Option<Value>,
    transaction: Option<String>,
    owner: Option<Owner>,
}

fn number(raw: &Value, width: usize) -> Result<BigUint, String> {
    raw.as_number()
        .and_then(|v| v.to_string().parse::<BigUint>().ok())
        .filter(|v| v.bits() <= width as u64)
        .ok_or_else(|| format!("expected an unsigned {width}-bit integer, got {raw}"))
}

impl Trace<'_> {
    pub(super) fn check_reference(&mut self, file: &str, through: usize) -> Result<(), String> {
        let raw = xumi::strict_json(&read_source(file)?)
            .map_err(|e| format!("{file}: E_REFERENCE: {e}"))?;
        let checks: Vec<Expected> =
            serde_json::from_value(raw).map_err(|e| format!("{file}: E_REFERENCE: {e}"))?;
        if !(1..=4096).contains(&checks.len()) {
            return Err("E_REFERENCE: expected 1..4096 updates".into());
        }
        let mut seen = BTreeSet::new();
        for check in checks {
            let n = check.sample;
            let name = self.local(&check.path)?;
            if n == 0 || !seen.insert((n, name.to_owned())) {
                return Err(format!(
                    "{file}: E_REFERENCE: invalid or duplicate update at {n}: {name}"
                ));
            }
            let update = self
                .compare_update(&check, name, through)
                .map_err(|e| format!("{file}: E_REFERENCE: {n} {name}: {e}"))?;
            self.references.push(update);
        }
        Ok(())
    }

    fn compare_update(
        &mut self,
        check: &Expected,
        name: &str,
        through: usize,
    ) -> Result<Value, String> {
        let n = check.sample;
        let design = self.window.design;
        let action = check.action.as_deref().unwrap_or("write");
        if !matches!(action, "write" | "hold" | "reset")
            || (action == "write") != check.value.is_some()
        {
            return Err("write needs a value; hold and reset take none".into());
        }
        let memory = design
            .memories
            .iter()
            .find(|m| m.name == name && m.write.is_some());
        let (width, domain, register) = if let Some(m) = memory {
            if action == "write" {
                if check.address.is_none_or(|a| a >= m.depth) {
                    return Err("expected an in-range write address".into());
                }
            } else if check.address.is_some() || check.mask.is_some() {
                return Err("address and mask require a memory write".into());
            }
            (m.width, m.domain.as_str(), None)
        } else {
            let id = self.signal(&check.path)?;
            let s = &design.signals[id];
            if !matches!(s.role, Role::Reg { .. })
                || check.address.is_some()
                || check.mask.is_some()
            {
                return Err("expected a register or writable memory".into());
            }
            (s.ty.width(), s.domain.as_deref().unwrap(), Some(id))
        };
        let expected = check.value.as_ref().map(|v| number(v, width)).transpose()?;
        let bits = check
            .mask
            .as_ref()
            .map(|v| number(v, width))
            .transpose()?
            .unwrap_or_else(|| mask(width));
        if bits.is_zero() {
            return Err("empty write mask".into());
        }
        let mut row = json!({"sample":n,"path":format!("{}.{}",self.graph.top,name),
            "action":action,"expected":check.value,"transaction":check.transaction});
        if let Some(address) = check.address {
            row["address"] = json!(address);
            row["mask"] = integer(&bits);
        }
        let owner = check
            .owner
            .as_ref()
            .map(|check| {
                let index = self.signal(&check.path)?;
                let s = &design.signals[index];
                if s.ty == Type::Clock {
                    return Err("clock is not an owner tag".to_owned());
                }
                let width = s.ty.width();
                Ok((index, width, number(&check.value, width)?))
            })
            .transpose()?;
        if n < self.window.first || n > through {
            row["status"] = json!("outside_history");
            return Ok(row);
        }
        let frame = self.window.frame(n);
        row["clock"] = self.window.clock(domain, n);
        let mut owner_status = None;
        if let Some((id, w, wanted)) = owner {
            let observed = frame.before.as_ref().map(|s| &s.signals[id]);
            let actual = observed.and_then(|v| known(v, w));
            owner_status = match actual {
                Some(actual) if actual == &wanted => None,
                Some(_) => Some("wrong_owner"),
                None => Some("unknown"),
            };
            row["owner"] = json!({"path":self.path(id),"expected":integer(&wanted),
                "actual":observed.map(|v|value(v,w))});
            if observed.is_some() {
                self.pending.push_back(Visit {
                    signal: id,
                    instant: Instant {
                        sample: n,
                        before: true,
                    },
                    bits: mask(w),
                    parent: None,
                    via: "owner",
                });
            }
        }
        let mut data = None;
        let mut target_status = None;
        let effect = if let Some(id) = register {
            self.pending.push_back(Visit {
                signal: id,
                instant: Instant {
                    sample: n,
                    before: false,
                },
                bits: bits.clone(),
                parent: None,
                via: "reference",
            });
            row["before"] = json!(frame.before.as_ref().map(|s| value(&s.signals[id], width)));
            let v = &frame.after.signals[id];
            row["after"] = value(v, width);
            data = Some(v);
            self.register_action(id, n)
        } else {
            let m = memory.unwrap();
            let p = m.write.as_ref().unwrap();
            row["driver"] = json!({"file":m.source.as_ref(),"at":p.at});
            if let Some(before) = &frame.before {
                let operands = &before.nodes;
                row["enable"] = value(&operands[p.enable], 1);
                row["actual_address"] =
                    value(&operands[p.address], design.nodes[p.address].ty.width());
                row["actual_mask"] = p
                    .mask
                    .map_or_else(|| integer(&mask(width)), |i| value(&operands[i], width));
            }
            if let Some(write) = self.window.write(m, n) {
                row["data"] = value(write.data, width);
                data = Some(write.data);
                if check.address != Some(write.address) {
                    target_status = Some("wrong_address");
                } else if bits != write.mask {
                    target_status = Some("wrong_mask");
                }
                "write"
            } else {
                match frame.action(domain) {
                    ClockAction::Reset => "reset",
                    ClockAction::Capture => "hold",
                    ClockAction::Hold => "idle",
                }
            }
        };
        row["effect"] = json!(effect);
        let status = match (action, effect) {
            (_, "unknown") => "unknown",
            ("write", "reset") => "cancelled",
            ("write", "hold" | "idle") => "missing_write",
            ("reset", other) if other != "reset" => "missing_reset",
            ("hold", "write") => "unexpected_write",
            ("hold", "reset") => "unexpected_reset",
            _ if target_status.is_some() => target_status.unwrap(),
            _ if owner_status.is_some() => owner_status.unwrap(),
            _ => match (expected, data) {
                (Some(_), Some(v)) if &v.known & &bits != bits => "unknown",
                (Some(expect), Some(v)) if (&expect ^ &v.value) & bits != BigUint::ZERO => {
                    "wrong_value"
                }
                _ => "matched",
            },
        };
        row["status"] = json!(status);
        // Disabled writes are absent from the RAM data lineage. Preserve
        // the control path for the independent update that failed instead.
        if let Some(port) = memory
            .and_then(|m| m.write.as_ref())
            .filter(|_| effect == "hold" && action == "write")
        {
            let at = Instant {
                sample: n,
                before: true,
            };
            self.expression(&mut row, at, port.enable, 1u8.into(), "write_enable")?;
            if let Some(id) = port.mask {
                self.expression(&mut row, at, id, mask(width), "write_mask")?;
            }
        }
        Ok(row)
    }
}
