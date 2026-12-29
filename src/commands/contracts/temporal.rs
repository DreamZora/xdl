//! Caller-defined units and causes are input data, not executable callbacks.
use super::monitor::{Issue, Point};
use super::replay::{number, unsigned};
use super::Completion;
use num_bigint::BigUint;
use serde_json::{json, Value};

#[derive(Default)]
pub(super) struct Done {
    pub triggers: usize,
    level: u8,
}

impl Done {
    pub fn step(&mut self, point: &Point, rule: &Completion) -> Result<(), Issue> {
        if point.before() {
            point.expect(&rule.mode, &rule.field, &json!(self.level))?;
            let trigger = if point.reset {
                0
            } else {
                point.request["trigger"]
                    .as_u64()
                    .ok_or_else(|| point.invalid("missing trigger"))? as u8
            };
            self.triggers += trigger as usize;
            self.level = if !point.reset && rule.mode == "sticky" {
                self.level | trigger
            } else {
                trigger
            };
        } else {
            if point.reset {
                self.level = 0;
            }
            point.expect(&rule.mode, &rule.field, &json!(self.level))?;
        }
        Ok(())
    }
}

pub(super) struct Drain {
    pub pending: BigUint,
    credited: BigUint,
    debited: BigUint,
    cancelled: BigUint,
    attempts: usize,
    breaks: usize,
    pub drains: usize,
    premise_absent: usize,
    wait: usize,
    peak_wait: usize,
    status: &'static str,
}

impl Default for Drain {
    fn default() -> Self {
        Self {
            pending: BigUint::ZERO,
            credited: BigUint::ZERO,
            debited: BigUint::ZERO,
            cancelled: BigUint::ZERO,
            attempts: 0,
            breaks: 0,
            drains: 0,
            premise_absent: 0,
            wait: 0,
            peak_wait: 0,
            status: "untriggered",
        }
    }
}

impl Drain {
    pub fn step(&mut self, point: &Point, bound: usize) -> Result<(), Issue> {
        if point.reset {
            if self.pending != BigUint::ZERO {
                self.status = "cancelled";
                self.cancelled += std::mem::take(&mut self.pending);
            }
            self.wait = 0;
            return Ok(());
        }
        if !point.before() {
            if self.wait >= bound {
                self.status = "timeout";
                return Err(point.difference(
                    "drain",
                    "pending",
                    &json!(0),
                    &number(&self.pending),
                ));
            }
            return Ok(());
        }
        let delta = &point.request["drain"];
        let credit = unsigned(&delta["credit"]).ok_or_else(|| point.invalid("missing drain"))?;
        let debit = unsigned(&delta["debit"]).unwrap();
        if debit > self.pending {
            self.status = "imbalance";
            return Err(point.difference(
                "balance",
                "debit",
                &json!(format!("0..{}", self.pending)),
                &delta["debit"],
            ));
        }
        let work = self.pending != BigUint::ZERO;
        let enabled = delta["premise"] == 1 && credit == BigUint::ZERO;
        self.pending -= &debit;
        self.pending += &credit;
        self.credited += credit;
        self.debited += debit;
        if !work {
            if self.pending != BigUint::ZERO {
                self.status = "pending";
            }
        } else if !enabled {
            self.premise_absent += 1;
            self.breaks += usize::from(self.wait > 0);
            self.wait = 0;
            self.status = "premise_absent";
        } else {
            self.attempts += usize::from(self.wait == 0);
            self.wait += 1;
            self.peak_wait = self.peak_wait.max(self.wait);
            if self.pending == BigUint::ZERO {
                self.wait = 0;
                self.drains += 1;
                self.status = "observed";
            } else {
                self.status = "incomplete";
            }
        }
        Ok(())
    }

    pub fn report(&self, bound: usize) -> Value {
        json!({"bound":bound,"status":self.status,"pending":number(&self.pending),
            "credited":number(&self.credited),"debited":number(&self.debited),
            "cancelled":number(&self.cancelled),"attempts":self.attempts,
            "breaks":self.breaks,"drains":self.drains,"premise_absent":self.premise_absent,
            "wait":self.wait,"peak_wait":self.peak_wait})
    }
}
