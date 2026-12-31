//! Bind a finite calendar once, before considering reachability or budgets.
//! Every coordinate is an independent choice unless an input assumption fixes it.
use num_bigint::BigUint;
use num_traits::{One, Zero};
use serde::Deserialize;
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use xumi::ir::{Design, Role, Type};
use xumi::sim::Values;

type Fields = BTreeMap<String, Value>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Calendar {
    format: String,
    first: usize,
    events: Vec<Row>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Row {
    inputs: Fields,
    #[serde(default)]
    assume: Fields,
    #[serde(default)]
    when: Fields,
    #[serde(default)]
    expect: Fields,
    #[serde(default)]
    mask: Fields,
}

fn number(name: &str, raw: &Value, width: usize) -> Result<BigUint, String> {
    let value = raw
        .as_number()
        .and_then(|n| n.as_str().parse::<BigUint>().ok())
        .ok_or_else(|| format!("expected unsigned integer for {name}"))?;
    if value.bits() > width as u64 {
        return Err(format!("{name}={value} does not fit {width} bits"));
    }
    Ok(value)
}

pub(super) struct Plan {
    pub first: usize,
    pub events: Vec<Event>,
    pub outputs: Values,
    pub paths: Option<usize>,
}

pub(super) struct Event {
    inputs: BTreeMap<String, Vec<BigUint>>,
    pub when: Values,
    pub checks: Vec<Check>,
}

pub(super) struct Check {
    pub name: String,
    pub mask: BigUint,
    expected: Expected,
}

enum Expected {
    Constant(BigUint),
    Input(usize, String),
}

impl Check {
    pub fn expected<'a>(&'a self, inputs: &'a [Values]) -> &'a BigUint {
        match &self.expected {
            Expected::Constant(value) => value,
            Expected::Input(i, pin) => &inputs[*i][pin],
        }
    }
}

#[derive(PartialEq)]
struct Ports {
    inputs: BTreeMap<String, Type>,
    outputs: BTreeMap<String, usize>,
}

impl Ports {
    fn from(d: &Design) -> Self {
        let mut inputs = BTreeMap::new();
        let mut outputs = BTreeMap::new();
        for s in &d.signals {
            match s.role {
                Role::Input => {
                    inputs.insert(s.name.clone(), s.ty);
                }
                Role::Output { .. } => {
                    outputs.insert(s.name.clone(), s.ty.width());
                }
                _ => (),
            }
        }
        Self { inputs, outputs }
    }

    fn bind(&self, mut row: Row, step: usize) -> Result<Event, String> {
        if !row.inputs.keys().eq(self.inputs.keys()) {
            return Err(format!(
                "expected inputs {:?}, got {:?}",
                self.inputs.keys(),
                row.inputs.keys()
            ));
        }
        let mut inputs = BTreeMap::new();
        for (name, raw) in row.inputs {
            let width = self.inputs[&name].width();
            let domain = raw
                .as_array()
                .map(Vec::as_slice)
                .unwrap_or(std::slice::from_ref(&raw));
            if domain.is_empty() {
                return Err(format!("empty domain for {name}"));
            }
            let mut options = Vec::new();
            let mut seen = BTreeSet::new();
            for n in domain {
                let value = number(&name, n, width)?;
                if !seen.insert(value.clone()) {
                    return Err(format!("duplicate choice for {name}: {value}"));
                }
                options.push(value);
            }
            if let Some(n) = row.assume.remove(&name) {
                let fixed = number(&name, &n, width)?;
                options.retain(|v| v == &fixed);
            }
            inputs.insert(name, options);
        }
        if let Some(name) = row.assume.keys().next() {
            return Err(format!("assume must name an input, got {name}"));
        }
        if row.expect.is_empty() && !row.when.is_empty() {
            return Err("when requires expect".into());
        }
        let mut when = Values::new();
        for (name, raw) in row.when {
            let width = self
                .inputs
                .get(&name)
                .map(|t| t.width())
                .or_else(|| self.outputs.get(&name).copied())
                .ok_or_else(|| format!("unknown guard pin {name}"))?;
            when.insert(name.clone(), number(&name, &raw, width)?);
        }
        let mut checks = Vec::new();
        for (name, raw) in row.expect {
            let &width = self
                .outputs
                .get(&name)
                .ok_or_else(|| format!("unknown output {name}"))?;
            let expected = if let Some(path) = raw.as_str() {
                let reference = path
                    .strip_prefix("inputs.")
                    .and_then(|s| s.split_once('.'))
                    .and_then(|(i, pin)| Some((i.parse::<usize>().ok()?, pin)))
                    .filter(|(i, pin)| {
                        (1..=step).contains(i)
                            && self.inputs.get(*pin).is_some_and(|ty| ty.width() == width)
                    });
                let (i, pin) = reference.ok_or_else(|| {
                    format!("{name}: expected inputs.1..{step}.PIN of width {width}, got {path}")
                })?;
                Expected::Input(i - 1, pin.into())
            } else {
                Expected::Constant(number(&name, &raw, width)?)
            };
            let mask = match row.mask.remove(&name) {
                Some(raw) => number(&name, &raw, width)?,
                None => full(width),
            };
            if mask.is_zero() {
                return Err(format!("zero mask cannot observe {name}"));
            }
            checks.push(Check {
                name,
                mask,
                expected,
            });
        }
        if let Some(name) = row.mask.keys().next() {
            return Err(format!("mask requires expected output {name}"));
        }
        Ok(Event {
            inputs,
            when,
            checks,
        })
    }
}

fn full(width: usize) -> BigUint {
    (BigUint::one() << width) - 1u32
}

impl Plan {
    pub fn bind(d: &Design, reference: Option<&Design>, raw: Value) -> Result<Self, String> {
        let spec: Calendar =
            serde_json::from_value(raw).map_err(|e| format!("E_VERIFY: calendar: {e}"))?;
        if spec.format != "xumi-calendar-v1"
            || !(1..=4096).contains(&spec.events.len())
            || !(1..=spec.events.len()).contains(&spec.first)
        {
            return Err(
                "E_VERIFY: expected xumi-calendar-v1 with 1 <= first <= event count <= 4096".into(),
            );
        }
        let ports = Ports::from(d);
        if reference.is_some_and(|r| ports != Ports::from(r)) {
            return Err(
                "E_VERIFY: calendar interface mismatch: check input types and output widths".into(),
            );
        }
        if ports.outputs.is_empty() {
            return Err("E_VERIFY: calendar requires at least one output".into());
        }
        let mut events = Vec::new();
        let mut paths = Some(1usize);
        for (i, row) in spec.events.into_iter().enumerate() {
            if i + 1 < spec.first && !row.expect.is_empty() {
                return Err(format!("E_VERIFY: event {}: expect precedes first", i + 1));
            }
            let event = ports
                .bind(row, i + 1)
                .map_err(|message| format!("E_VERIFY: event {}: {message}", i + 1))?;
            for options in event.inputs.values() {
                paths = if options.is_empty() {
                    Some(0)
                } else {
                    paths.and_then(|n| n.checked_mul(options.len()))
                };
            }
            events.push(event);
        }
        if reference.is_none() && events.iter().all(|e| e.checks.is_empty()) {
            return Err("E_VERIFY: calendar requires --equiv NEW or an expect clause".into());
        }
        let outputs = ports
            .outputs
            .into_iter()
            .map(|(name, width)| (name, full(width)))
            .collect();
        Ok(Plan {
            first: spec.first,
            events,
            outputs,
            paths,
        })
    }

    // Mixed radix, last event and lexically last pin varying fastest.
    pub fn inputs(&self, mut ordinal: usize) -> Vec<Values> {
        let mut path = Vec::with_capacity(self.events.len());
        for event in self.events.iter().rev() {
            let mut row = Values::new();
            for (name, options) in event.inputs.iter().rev() {
                let digit = ordinal % options.len();
                ordinal /= options.len();
                row.insert(name.clone(), options[digit].clone());
            }
            path.push(row);
        }
        path.reverse();
        path
    }
}
