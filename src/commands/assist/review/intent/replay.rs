//! Only entered after the ordinary candidate replay has checked every row.
//! Never use an unvalidated input map to advance a domain clock.
use super::{error, invalid, Build, Test};
use crate::vectors::{Event, Row};
use num_bigint::BigUint;
use num_traits::One;
use serde::{Deserialize, Serialize};
use serde_json::{json, Number, Value};
use std::collections::BTreeMap;
use xumi::ir::Role;
use xumi::sim::{ClockAction, SamplingClock};

fn simulation_error(e: xumi::Error) -> Value {
    error(e.code, e.message)
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Trigger {
    inputs: BTreeMap<String, Number>,
    domain: Option<String>,
}

// A sampled input combination is evidence of activation only at a real
// capture. An event holding a clock high is not another sampling edge.
pub(super) fn activation(
    test: &Test,
    build: &Build,
    trigger: Option<&Trigger>,
    through: usize,
) -> Result<Value, Value> {
    let design = &build.root().design;
    let mut required = BTreeMap::new();
    let mut clock = SamplingClock::default();
    let mut domain = None;
    if let Some(rule) = trigger {
        if rule.inputs.is_empty() {
            return Err(invalid("expected at least one trigger input"));
        }
        if let Some(name) = &rule.domain {
            domain = Some(
                design
                    .domains
                    .get(name)
                    .ok_or_else(|| invalid(format!("unknown trigger domain {name}")))?,
            );
        } else if test.events && !design.domains.is_empty() {
            return Err(invalid(format!(
                "{}: specify a trigger domain for events",
                test.name
            )));
        }
        if domain.is_none() {
            domain = design.domains.values().next();
        }
        for (name, value) in &rule.inputs {
            let signal = design
                .signals
                .iter()
                .find(|s| s.name == *name && matches!(s.role, Role::Input))
                .ok_or_else(|| invalid(format!("unknown trigger input {name}")))?;
            let word = value.to_string().parse::<BigUint>().map_err(invalid)?;
            if word.bits() > signal.ty.width() as u64 {
                return Err(invalid(format!("trigger value too wide for {name}")));
            }
            required.insert(name, word);
        }
    }
    let mut hit = None;
    for (i, line) in test.text.lines().enumerate() {
        let (inputs, observed) = if test.events {
            let row: Event = serde_json::from_str(line).map_err(invalid)?;
            let observed = row.expect.is_some_and(|e| {
                e.0.iter().any(|(name, v)| {
                    v.is_some() && (test.outputs.is_empty() || test.outputs.contains(name))
                })
            });
            (row.inputs.0, observed)
        } else {
            let row: Row = serde_json::from_str(line).map_err(invalid)?;
            (row.inputs.0, row.expect.is_some_and(|e| !e.0.is_empty()))
        };
        let captured = match domain {
            Some(d) if test.events => {
                clock.advance(d, &inputs).map_err(simulation_error)? == ClockAction::Capture
            }
            Some(d) => !d
                .reset
                .as_ref()
                .is_some_and(|r| inputs[r].is_one() == d.active_high),
            None => true,
        };
        if i < through
            && captured
            && required
                .iter()
                .all(|(name, v)| inputs.get(*name) == Some(v))
        {
            hit.get_or_insert(i + 1);
        }
        if hit.is_some() && observed {
            return Ok(json!({"index":hit,"observed":i+1}));
        }
    }
    Ok(Value::Null)
}

// Refactoring also preserves observations for which no explicit expectation
// was supplied. Compare full words including unknown masks, not projected nulls.
pub(super) fn compare(test: &Test, old: &Build, new: &Build) -> Result<Value, Value> {
    let old = old.simulation_plan().map_err(simulation_error)?;
    let new = new.simulation_plan().map_err(simulation_error)?;
    if test.events {
        let mut a = old.event_interpreter().map_err(simulation_error)?;
        let mut b = new.event_interpreter().map_err(simulation_error)?;
        for (i, line) in test.text.lines().enumerate() {
            let row: Event = serde_json::from_str(line).map_err(invalid)?;
            let x = a
                .event_bits_phases(&row.inputs.0)
                .map_err(simulation_error)?;
            let y = b
                .event_bits_phases(&row.inputs.0)
                .map_err(simulation_error)?;
            if x != y {
                return Ok(json!({"event":i+1,"phase":if x.0 != y.0 {"before"} else {"after"}}));
            }
        }
    } else {
        let mut a = old.interpreter().map_err(simulation_error)?;
        let mut b = new.interpreter().map_err(simulation_error)?;
        for (i, line) in test.text.lines().enumerate() {
            let row: Row = serde_json::from_str(line).map_err(invalid)?;
            let x = a.step(&row.inputs.0).map_err(simulation_error)?;
            let y = b.step(&row.inputs.0).map_err(simulation_error)?;
            if x != y {
                return Ok(
                    json!({"sample":i+1,"phase":if x.before != y.before {"before"} else {"after"}}),
                );
            }
        }
    }
    Ok(Value::Null)
}
