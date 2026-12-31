//! Pair by an explicit edge distance or by acceptance order within one reset
//! interval. Neither interpretation suppresses the raw before/after evidence.
use super::{
    samples::{display, unknown},
    Rules, Stats,
};
use crate::vectors::numbers;
use num_bigint::BigUint;
use num_traits::{One, Zero};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, VecDeque};
use xumi::ir::{Design, Domain, Role, Type};
use xumi::sim::{memory::Bits, ClockAction, ObservedBits, SamplingClock, Values};

type Word = Bits<BigUint>;

struct Accepted<T> {
    index: usize,
    inputs: Values,
    value: T,
}

struct Delay {
    shift: i64,
    pin: String,
    width: usize,
    pending: VecDeque<Accepted<Word>>,
    stats: Stats,
    tail: usize,
}

impl Delay {
    fn sample(&mut self, index: usize, inputs: &Values, after: [&ObservedBits; 2]) {
        let earlier = usize::from(self.shift < 0);
        self.pending.push_back(Accepted {
            index,
            inputs: inputs.clone(),
            value: after[earlier][&self.pin].clone(),
        });
        if self.pending.len() as u64 <= self.shift.unsigned_abs() {
            return;
        }
        let prev = self.pending.pop_front().unwrap();
        let current = &after[1 - earlier][&self.pin];
        let (old, new, old_index, new_index, old_inputs, new_inputs) = if earlier == 0 {
            (
                &prev.value,
                current,
                prev.index,
                index,
                &prev.inputs,
                inputs,
            )
        } else {
            (
                current,
                &prev.value,
                index,
                prev.index,
                inputs,
                &prev.inputs,
            )
        };
        let partial = unknown(old, self.width) || unknown(new, self.width);
        self.stats.record(old != new, partial, || {
            json!({
                "kind": "delay", "signal": self.pin, "phase": "after", "index": index,
                "old_index": old_index, "new_index": new_index,
                "old": display(old, self.width), "new": display(new, self.width),
                "inputs": numbers(inputs), "old_inputs": numbers(old_inputs), "new_inputs": numbers(new_inputs)
            })
        });
    }

    fn flush(&mut self) {
        self.tail += self.pending.len();
        self.pending.clear();
    }

    fn finish(mut self) -> (String, Value) {
        self.flush();
        let mut result = self.stats.report();
        result["edges"] = json!(self.shift);
        result["tail"] = json!(self.tail);
        (self.pin, result)
    }
}

struct Field {
    name: String,
    width: usize,
    input: bool,
}

impl Field {
    fn new(designs: [&Design; 2], name: &str) -> Result<Self, String> {
        let lookup = |d: &Design| {
            d.signals
                .iter()
                .find(|s| {
                    s.name == name
                        && matches!(s.role, Role::Input | Role::Output { .. })
                        && s.ty != Type::Clock
                })
                .map(|s| (s.ty.width(), matches!(s.role, Role::Input)))
                .ok_or_else(|| {
                    format!(
                        "E_DIFF: expected an input or output pin under {}, got {name:?}",
                        d.module
                    )
                })
        };
        let (width, input) = lookup(designs[0])?;
        if (width, input) != lookup(designs[1])? {
            return Err(format!("E_DIFF: {name} changed direction or width"));
        }
        Ok(Self {
            name: name.into(),
            width,
            input,
        })
    }

    fn value(&self, inputs: &Values, before: &ObservedBits) -> Word {
        if self.input {
            Bits {
                value: inputs[&self.name].clone(),
                known: (BigUint::one() << self.width) - 1u32,
            }
        } else {
            before[&self.name].clone()
        }
    }
}

#[derive(Default)]
struct Ledger {
    accepted: usize,
    unpaired: usize,
    pending: VecDeque<Accepted<Vec<Word>>>,
}

struct Channel {
    name: String,
    control: Vec<Field>,
    payload: Vec<Field>,
    sides: [Ledger; 2],
    shifted: usize,
    first_shift: Option<[usize; 2]>,
    first_unpaired: Option<Value>,
    uncertain: bool,
    first_unknown_control: Option<Value>,
    skipped_edges: usize,
    stats: Stats,
}

impl Channel {
    fn new(designs: [&Design; 2], name: &str) -> Result<Self, String> {
        let (gate, fields) = name
            .split_once(':')
            .ok_or("E_DIFF: expected --transaction VALID[&READY]:DATA[,TAG]")?;
        let pins = |list: &str, separator: char| {
            let mut seen = BTreeSet::new();
            list.split(separator)
                .map(|name| {
                    if !seen.insert(name) {
                        return Err(format!("E_DIFF: repeated pin {name}"));
                    }
                    Field::new(designs, name)
                })
                .collect::<Result<Vec<_>, String>>()
        };
        let control = pins(gate, '&')?;
        if let Some(f) = control.iter().find(|f| f.width != 1) {
            return Err(format!(
                "E_DIFF: transaction control {} must be one bit",
                f.name
            ));
        }
        Ok(Self {
            name: name.into(),
            control,
            payload: pins(fields, ',')?,
            sides: Default::default(),
            shifted: 0,
            first_shift: None,
            first_unpaired: None,
            uncertain: false,
            first_unknown_control: None,
            skipped_edges: 0,
            stats: Stats::default(),
        })
    }

    fn sample(&mut self, index: usize, inputs: &Values, before: [&ObservedBits; 2]) {
        if self.uncertain {
            self.skipped_edges += 1;
            return;
        }
        // A definite zero dominates an unknown sibling of the same AND.
        // If either acceptance is indeterminate the two sequence positions
        // cannot be related again until reset. Keep the last known prefix.
        let acceptance = before.map(|frame| {
            let mut gate = Some(true);
            for field in &self.control {
                let value = field.value(inputs, frame);
                if value.known.is_zero() {
                    gate = None;
                } else if value.value.is_zero() {
                    return Some(false);
                }
            }
            gate
        });
        if acceptance.contains(&None) {
            self.uncertain = true;
            self.stats.unknown += 1;
            self.skipped_edges += 1;
            self.first_unknown_control.get_or_insert_with(|| {
                json!({
                    "index": index, "inputs": numbers(inputs),
                    "old": acceptance[0], "new": acceptance[1]
                })
            });
            return;
        }
        for ((s, frame), enabled) in self.sides.iter_mut().zip(before).zip(acceptance) {
            if enabled != Some(true) {
                continue;
            }
            let value = self
                .payload
                .iter()
                .map(|f| f.value(inputs, frame))
                .collect();
            s.pending.push_back(Accepted {
                index,
                inputs: inputs.clone(),
                value,
            });
            s.accepted += 1;
        }
        if self.sides.iter().any(|s| s.pending.is_empty()) {
            return;
        }
        let [x, y] = self
            .sides
            .each_mut()
            .map(|s| s.pending.pop_front().unwrap());
        if x.index != y.index {
            self.shifted += 1;
            self.first_shift.get_or_insert([x.index, y.index]);
        }
        let partial = |values: &[Word]| {
            self.payload
                .iter()
                .zip(values)
                .any(|(f, v)| unknown(v, f.width))
        };
        let number = self.stats.compared + 1;
        let uncertain = partial(&x.value) || partial(&y.value);
        self.stats.record(x.value != y.value, uncertain, || {
            json!({
                "kind": "transaction", "transaction": number, "signal": self.name,
                "phase": "before", "index": index, "old_index": x.index, "new_index": y.index,
                "old": payload(&self.payload, &x.value), "new": payload(&self.payload, &y.value),
                "inputs": numbers(inputs), "old_inputs": numbers(&x.inputs), "new_inputs": numbers(&y.inputs)
            })
        });
    }

    fn flush(&mut self, reason: &str) {
        for (side, s) in ["old", "new"].into_iter().zip(&mut self.sides) {
            if let Some(item) = s.pending.front() {
                self.first_unpaired.get_or_insert_with(|| {
                    json!({"side":side,"index":item.index,
                    "reason":if self.uncertain {"unknown_control"} else {reason},
                    "inputs":numbers(&item.inputs),"value":payload(&self.payload,&item.value)})
                });
            }
            s.unpaired += s.pending.len();
            s.pending.clear();
        }
        self.uncertain = false;
    }

    fn finish(mut self) -> Value {
        self.flush("end_of_trace");
        let mut result = self.stats.report();
        if self.first_unpaired.is_some() && self.stats.differences == 0 && self.stats.unknown == 0 {
            result["status"] = json!("unmatched");
        }
        let [old, new] = self.sides;
        result["old"] = json!(old.accepted);
        result["new"] = json!(new.accepted);
        result["unmatched_old"] = json!(old.unpaired);
        result["unmatched_new"] = json!(new.unpaired);
        result["first_unmatched"] = json!(self.first_unpaired);
        result["first_unknown_control"] = json!(self.first_unknown_control);
        result["skipped_edges"] = json!(self.skipped_edges);
        result["channel"] = json!(self.name);
        result["shifted"] = json!(self.shifted);
        result["first_shift"] = json!(self.first_shift);
        result
    }
}

fn payload(fields: &[Field], values: &[Word]) -> Value {
    Value::Object(
        fields
            .iter()
            .zip(values)
            .map(|(f, v)| (f.name.clone(), display(v, f.width)))
            .collect(),
    )
}

pub(super) struct Alignment<'a> {
    domain: Option<&'a Domain>,
    events: bool,
    clock: SamplingClock,
    channels: Vec<Channel>,
    delays: Vec<Delay>,
}

fn select<'a>(d: &'a Design, rules: &Rules) -> Result<&'a Domain, String> {
    let mut domains = d
        .domains
        .values()
        .filter(|domain| rules.clock.as_ref().is_none_or(|c| *c == domain.clock));
    let domain = domains.next().ok_or_else(|| {
        format!(
            "E_DIFF: {} needs a matching clock for delays or transactions",
            d.module
        )
    })?;
    if domains.next().is_some() {
        return Err(format!(
            "E_DIFF: ambiguous clock domain under {}; select one with --clock",
            d.module
        ));
    }
    Ok(domain)
}

impl<'a> Alignment<'a> {
    pub(super) fn new(designs: [&'a Design; 2], rules: &Rules) -> Result<Self, String> {
        let domain = if rules.transactions.is_empty() && rules.delays.is_empty() {
            if rules.clock.is_some() {
                return Err("E_DIFF: --clock requires --delay or --transaction".into());
            }
            None
        } else {
            let a = select(designs[0], rules)?;
            let b = select(designs[1], rules)?;
            if a.clock != b.clock
                || a.edge != b.edge
                || a.reset != b.reset
                || a.active_high != b.active_high
                || a.mode != b.mode
            {
                return Err("E_DIFF: clock edge or reset contracts differ".into());
            }
            Some(a)
        };
        let channels = rules
            .transactions
            .iter()
            .map(|name| Channel::new(designs, name))
            .collect::<Result<_, _>>()?;
        let mut delays = Vec::new();
        for (name, &shift) in &rules.delays {
            let pin = Field::new(designs, name)?;
            if pin.input {
                return Err(format!("E_DIFF: delay requires an output, got {name}"));
            }
            delays.push(Delay {
                shift,
                pin: pin.name,
                width: pin.width,
                pending: VecDeque::new(),
                stats: Stats::default(),
                tail: 0,
            });
        }
        Ok(Self {
            domain,
            events: rules.events,
            clock: SamplingClock::default(),
            channels,
            delays,
        })
    }

    pub(super) fn sample(
        &mut self,
        index: usize,
        inputs: &Values,
        before: Option<[&ObservedBits; 2]>,
        after: [&ObservedBits; 2],
    ) -> Result<(), String> {
        let Some(domain) = self.domain else {
            return Ok(());
        };
        let action = if self.events {
            self.clock
                .advance(domain, inputs)
                .map_err(|e| format!("{}: {}", e.code, e.message))?
        } else if domain
            .reset
            .as_ref()
            .is_some_and(|name| inputs[name].is_one() == domain.active_high)
        {
            ClockAction::Reset
        } else {
            ClockAction::Capture
        };
        match action {
            ClockAction::Hold => (),
            ClockAction::Reset => {
                for channel in &mut self.channels {
                    channel.flush("reset")
                }
                for delay in &mut self.delays {
                    delay.flush()
                }
            }
            ClockAction::Capture => {
                let before = before.ok_or("E_DIFF: no before observation for acceptance")?;
                for channel in &mut self.channels {
                    channel.sample(index, inputs, before)
                }
                for delay in &mut self.delays {
                    delay.sample(index, inputs, after)
                }
            }
        }
        Ok(())
    }

    pub(super) fn clock(&self) -> Option<&'a str> {
        self.domain.map(|domain| domain.clock.as_str())
    }

    pub(super) fn finish(self) -> (BTreeMap<String, Value>, Vec<Value>) {
        (
            self.delays.into_iter().map(Delay::finish).collect(),
            self.channels.into_iter().map(Channel::finish).collect(),
        )
    }
}
