//! Delivery consumes old state; cancellation wins over both delivery and
//! replacement. The implicit-cycle and explicit-clock paths share this ledger.
use super::plan::{Cross, Order, Pin, Read, Score};
use crate::vectors::Pin as _;
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::collections::VecDeque;

type Payload = Vec<BigUint>;

fn values(tuple: &Payload) -> Vec<Value> {
    tuple.iter().map(|v| v.json()).collect()
}

fn read(pins: &[Pin], row: &impl Read) -> Result<Payload, String> {
    pins.iter().map(|pin| row.value(pin).cloned()).collect()
}

struct Pending {
    source: usize,
    step: usize,
    word: Payload,
}

#[derive(Default)]
pub(super) struct Board {
    accepted: usize,
    delivered: usize,
    cancelled: usize,
    pending: VecDeque<Pending>,
}

pub(super) struct SampleAt {
    pub source: usize,
    pub step: usize,
    pub accept: bool,
    pub deliver: bool,
    pub reset: bool,
    pub timeout: Option<usize>,
}

impl Board {
    pub fn observe(
        &mut self,
        rule: &Score,
        row: &impl Read,
        at: SampleAt,
    ) -> Result<Option<Value>, String> {
        if at.reset
            || rule
                .cancel
                .as_ref()
                .map(|test| test.matches(row))
                .transpose()?
                .unwrap_or(false)
        {
            self.cancelled += self.pending.len();
            self.pending.clear();
            return Ok(None);
        }
        if at.deliver && rule.deliver.matches(row)? {
            let actual = read(&rule.actual, row)?;
            let mut outstanding = self.pending.iter();
            let candidate = match rule.order {
                Order::Fifo => Some(0),
                Order::Any => outstanding.position(|p| p.word == actual),
                Order::Id => outstanding.position(|p| p.word[0] == actual[0]),
            };
            let matched = candidate.and_then(|i| self.pending.get(i));
            if matched.is_none_or(|p| p.word != actual) {
                let expected = matched.or_else(|| self.pending.front());
                return Ok(Some(json!({
                    "source_step":at.source,"score":rule.name,
                    "kind":if expected.is_some() {"mismatch"} else {"unexpected"},
                    "accepted_at":expected.map(|p|p.source),
                    "expected":expected.map(|p|values(&p.word)),
                    "actual":values(&actual)
                })));
            }
            self.pending.remove(candidate.expect("matched entry"));
            self.delivered += 1;
        }
        // An acceptance is still allowed to retire on its last tick.
        // Retiring something newer cannot extend the oldest deadline.
        if let (Some(limit), Some(oldest)) = (at.timeout, self.pending.front()) {
            if at.step - oldest.step >= limit {
                return Ok(Some(json!({
                    "source_step":at.source, "score":rule.name, "kind":"timeout",
                    "accepted_at":oldest.source, "expected":values(&oldest.word),
                    "actual":null, "timeout":limit
                })));
            }
        }
        if at.accept && rule.accept.matches(row)? {
            let word = read(&rule.expected, row)?;
            if matches!(rule.order, Order::Id) {
                if let Some(other) = self.pending.iter().find(|p| p.word[0] == word[0]) {
                    return Ok(Some(json!({
                        "source_step":at.source, "score":rule.name, "kind":"duplicate_id",
                        "accepted_at":other.source, "expected":values(&other.word),
                        "actual":values(&word)
                    })));
                }
            }
            self.pending.push_back(Pending {
                source: at.source,
                step: at.step,
                word,
            });
            self.accepted += 1;
        }
        Ok(None)
    }

    pub fn pending(&self) -> usize {
        self.pending.len()
    }
    pub fn incomplete(&self) -> bool {
        !self.pending.is_empty()
    }
    pub fn untriggered(&self) -> bool {
        self.delivered == 0
    }

    pub fn summary(&self) -> Value {
        json!({"accepted":self.accepted,"delivered":self.delivered,
            "cancelled":self.cancelled,"pending":self.pending.len()})
    }
}

#[derive(Default)]
struct Hits {
    count: usize,
    first: Option<usize>,
}

pub(super) struct Coverage(Vec<Hits>);

impl Coverage {
    pub fn new(cross: &Cross) -> Self {
        Self(cross.bins.iter().map(|_| Hits::default()).collect())
    }

    pub fn observe(&mut self, cross: &Cross, row: &impl Read, step: usize) -> Result<(), String> {
        if cross
            .when
            .as_ref()
            .map(|test| test.matches(row))
            .transpose()?
            .unwrap_or(true)
        {
            let values = read(&cross.axes, row)?;
            if let Some(index) = cross.bins.iter().position(|bin| bin == &values) {
                self.0[index].count += 1;
                self.0[index].first.get_or_insert(step);
            }
        }
        Ok(())
    }

    pub fn missing(&self) -> bool {
        self.0.iter().any(|hits| hits.count == 0)
    }

    pub fn summary(&self, cross: &Cross) -> Value {
        Value::Array(cross.bins.iter().zip(&self.0)
            .map(|(bin,hits)|json!({"values":values(bin),"hits":hits.count,"first":hits.first}))
            .collect())
    }
}
