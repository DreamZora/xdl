//! Bind each local domain to its actual top pins before looking up an update.
//! Runs of stopped clocks cost one search, not one trace row per idle level.
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;

#[derive(Deserialize)]
pub(super) struct Domain {
    pub clock: String,
    pub edge: String,
    pub reset: Option<Reset>,
    pub at: Value,
}

#[derive(Deserialize, Clone, PartialEq, Eq, PartialOrd, Ord, serde::Serialize)]
pub(super) struct Reset {
    pub signal: String,
    pub active_high: bool,
    pub mode: String,
    release_stages: usize,
}

#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, serde::Serialize)]
pub(super) struct Bound {
    pub clock: String,
    edge: String,
    reset: Option<Reset>,
}

impl Domain {
    pub(super) fn bind(&self, controls: &BTreeMap<String, String>) -> Bound {
        let bound = |s: &String| controls.get(s).unwrap_or(s).clone();
        let mut reset = self.reset.clone();
        if let Some(r) = &mut reset {
            r.signal = bound(&r.signal);
        }
        Bound {
            clock: bound(&self.clock),
            edge: self.edge.clone(),
            reset,
        }
    }
}

#[derive(serde::Serialize)]
pub(super) struct Update {
    pub event: usize,
    edge: bool,
    pub action: &'static str,
}

#[derive(Default)]
pub(super) struct Timeline {
    schedules: BTreeMap<Bound, Vec<Update>>,
    top: BTreeMap<String, Bound>,
    pub registers: BTreeMap<String, (Bound, Value)>,
}

impl Timeline {
    pub fn add(&mut self, domain: Bound, key: Option<&str>, rows: &[Value]) -> Result<(), String> {
        if let Some(k) = key {
            self.top.insert(k.to_owned(), domain.clone());
        }
        if self.schedules.contains_key(&domain) {
            return Ok(());
        }
        let mut previous = None;
        let mut remaining = 0;
        let mut updates = Vec::new();
        for (i, row) in rows.iter().enumerate() {
            let event = i + 1;
            let pin = |name: &str| match row["inputs"][name].as_u64() {
                Some(level @ 0..=1) => Ok(level == 1),
                _ => Err(format!("event {event}: expected level for {name}")),
            };
            let level = pin(&domain.clock)?;
            let edge = previous.is_some_and(|old| old != level)
                && match domain.edge.as_str() {
                    "rising" => level,
                    "falling" => !level,
                    "both" => true,
                    _ => return Err("invalid edge".into()),
                };
            previous = Some(level);
            let mut reset = false;
            if let Some(r) = &domain.reset {
                if pin(&r.signal)? == r.active_high && (edge || r.mode != "sync") {
                    remaining = r.release_stages;
                    reset = true;
                }
            }
            let action = if reset {
                "reset"
            } else if !edge {
                continue;
            } else if remaining > 0 {
                remaining -= 1;
                "release_hold"
            } else {
                "capture"
            };
            updates.push(Update {
                event,
                edge,
                action,
            });
        }
        self.schedules.insert(domain, updates);
        Ok(())
    }

    pub fn latest(&self, domain: &Bound, through: usize) -> Option<&Update> {
        let updates = &self.schedules[domain];
        let end = updates.partition_point(|change| change.event <= through);
        updates[..end].last()
    }

    pub fn active(&self, event: usize) -> Vec<Value> {
        self.top.iter().filter_map(|(key,domain)|{
            let u=self.latest(domain,event).filter(|u|u.event==event)?;
            Some(json!({"domain":key,"clock":domain.clock,"event":event,"edge":u.edge,"action":u.action}))
        }).collect()
    }
}
