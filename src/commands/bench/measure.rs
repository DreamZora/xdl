//! Registers commit together. A delivery consumes an older accepted tuple;
//! cancellation wins over both delivery and replacement at the same edge.
use super::plan::{Cross, Observation, Order, Pin, Score};
use crate::vectors::Pin as _;
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::collections::VecDeque;

type Payload = Vec<BigUint>;

fn values(tuple: &Payload) -> Vec<Value> {
    tuple.iter().map(|v| v.json()).collect()
}

fn read(pins: &[Pin], row: &Observation) -> Payload {
    pins.iter().map(|pin| pin.value(row).clone()).collect()
}

#[derive(Default)]
pub(super) struct Board {
    accepted: usize,
    delivered: usize,
    cancelled: usize,
    pending: VecDeque<(usize, Payload)>,
}

impl Board {
    pub fn observe(
        &mut self,
        rule: &Score,
        row: &Observation,
        reset: bool,
        source: usize,
    ) -> Option<Value> {
        if reset || rule.cancel.as_ref().is_some_and(|test| test.matches(row)) {
            self.cancelled += self.pending.len();
            self.pending.clear();
            return None;
        }
        if rule.deliver.matches(row) {
            let actual = read(&rule.actual, row);
            let mut outstanding = self.pending.iter();
            let hit = match rule.order {
                Order::Fifo => outstanding
                    .next()
                    .filter(|(_, word)| *word == actual)
                    .map(|_| 0),
                Order::Any => outstanding.position(|(_, word)| *word == actual),
            };
            let Some(i) = hit else {
                let oldest = self.pending.front();
                return Some(json!({
                    "source_step":source,"score":rule.name,
                    "kind":if oldest.is_some() {"mismatch"} else {"unexpected"},
                    "accepted_at":oldest.map(|(n,_)|n),
                    "expected":oldest.map(|(_,word)|values(word)),
                    "actual":values(&actual)
                }));
            };
            self.pending.remove(i);
            self.delivered += 1;
        }
        if rule.accept.matches(row) {
            self.pending.push_back((source, read(&rule.expected, row)));
            self.accepted += 1;
        }
        None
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

    pub fn observe(&mut self, cross: &Cross, row: &Observation, step: usize) {
        if cross.when.as_ref().is_none_or(|test| test.matches(row)) {
            let values = read(&cross.axes, row);
            if let Some(index) = cross.bins.iter().position(|bin| bin == &values) {
                self.0[index].count += 1;
                self.0[index].first.get_or_insert(step);
            }
        }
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
