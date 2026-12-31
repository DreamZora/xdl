//! Execute the original interpreter from reset, retaining only the requested
//! window. Never treat an unknown bit as the numeric backing slot.
use super::{integer, mask};
use crate::vectors::{Event, Row};
use num_bigint::BigUint;
use num_traits::One;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::ir::{Design, Domain, Edge, Role};
use xumi::sim::{memory::Bits, ClockAction, SamplingClock, SimulationPlan, Snapshot};

pub(super) type Word = Bits<BigUint>;

pub(super) fn known(v: &Word, width: usize) -> Option<&BigUint> {
    (v.known == mask(width)).then_some(&v.value)
}

pub(super) fn value(v: &Word, width: usize) -> Value {
    if known(v, width).is_some() {
        integer(&v.value)
    } else {
        json!({"value":integer(&v.value),"known":integer(&v.known)})
    }
}

pub(super) struct Frame {
    pub before: Option<Snapshot>,
    pub after: Snapshot,
    ticks: BTreeMap<String, (bool, ClockAction)>,
}

impl Frame {
    pub fn action(&self, name: &str) -> ClockAction {
        self.ticks[name].1
    }

    pub fn phases(&self, before: bool) -> &Snapshot {
        if before {
            self.before.as_ref().expect("phase validated")
        } else {
            &self.after
        }
    }
}

pub(super) struct Window<'a> {
    pub design: &'a Design,
    pub first: usize,
    pub names: BTreeMap<&'a str, usize>,
    frames: Vec<Frame>,
}

pub(super) fn error(e: xumi::Error) -> String {
    format!(
        "{}:{}:{}: {}: {}",
        e.source.as_deref().unwrap_or("design"),
        e.at.line,
        e.at.column,
        e.code,
        e.message
    )
}

impl<'a> Window<'a> {
    pub fn replay(
        plan: &'a SimulationPlan,
        text: &str,
        events: bool,
        end: usize,
        history: usize,
    ) -> Result<Self, String> {
        let design = plan.design();
        let first = end.saturating_sub(history).max(1);
        let footprint = design
            .nodes
            .iter()
            .map(|n| n.ty.width())
            .chain(design.signals.iter().map(|s| s.ty.width()))
            .map(|w| std::mem::size_of::<Word>() + 2 * w.div_ceil(64) * 8)
            .fold(0usize, usize::saturating_add);
        if footprint.saturating_mul(2 * (end - first + 1)) > 128 << 20 {
            return Err("E_TARGET: snapshots exceed 128 MiB; reduce --history".into());
        }
        let names = design
            .signals
            .iter()
            .enumerate()
            .map(|(i, s)| (s.name.as_str(), i))
            .collect();
        let mut frames = Vec::new();
        let bad = |n: usize, e: xumi::Error| format!("row {n}: {}", error(e));
        let rows = text.lines().take(end).zip(1..);
        if events {
            let mut sim = plan.event_interpreter().map_err(error)?;
            let mut clocks = BTreeMap::<&str, SamplingClock>::new();
            for s in &design.signals {
                if matches!(
                    s.role,
                    Role::Reg { .. } | Role::SyncLevel { .. } | Role::Released
                ) {
                    clocks.entry(s.domain.as_deref().unwrap()).or_default();
                }
            }
            for m in &design.memories {
                if m.write.is_some() || m.read.mode != xumi::ir::ReadMode::Now {
                    clocks.entry(&m.domain).or_default();
                    clocks.entry(&m.read.domain).or_default();
                }
            }
            for (line, n) in rows {
                let row: Event =
                    serde_json::from_str(line).map_err(|e| format!("event {n}: E_VECTOR: {e}"))?;
                if let Some(expect) = row.expect {
                    sim.validate_expected(&expect.0).map_err(|e| bad(n, e))?;
                }
                let inputs = &row.inputs.0;
                let pair = if n >= first {
                    Some(sim.event_snapshot(inputs).map_err(|e| bad(n, e))?)
                } else {
                    sim.event_slots(inputs).map_err(|e| bad(n, e))?;
                    None
                };
                let mut ticks = BTreeMap::new();
                for (&name, clock) in &mut clocks {
                    let tick = clock
                        .advance_with_edge(&design.domains[name], inputs)
                        .map_err(|e| bad(n, e))?;
                    if pair.is_some() {
                        ticks.insert(name.to_owned(), tick);
                    }
                }
                if let Some((before, after)) = pair {
                    frames.push(Frame {
                        before: Some(before),
                        after,
                        ticks,
                    });
                }
            }
        } else {
            let mut sim = plan.interpreter().map_err(error)?;
            for (line, n) in rows {
                let row: Row =
                    serde_json::from_str(line).map_err(|e| format!("sample {n}: E_VECTOR: {e}"))?;
                row.validate(design, n, |v| sim.validate(v, true))
                    .map_err(|e| bad(n, e))?;
                let inputs = &row.inputs.0;
                if n < first {
                    sim.step(inputs).map_err(|e| bad(n, e))?;
                    continue;
                }
                let (before, after) = sim.step_snapshot(inputs).map_err(|e| bad(n, e))?;
                let ticks = design
                    .domains
                    .iter()
                    .map(|(name, d)| {
                        let active = inputs[d.reset.as_ref().unwrap()].is_one() == d.active_high;
                        let action = if active {
                            ClockAction::Reset
                        } else {
                            ClockAction::Capture
                        };
                        (name.clone(), (true, action))
                    })
                    .collect();
                frames.push(Frame {
                    before,
                    after,
                    ticks,
                });
            }
        }
        if frames.len() != end - first + 1 {
            return Err(format!("E_VECTOR: trace ends before requested row {end}"));
        }
        Ok(Self {
            design,
            names,
            first,
            frames,
        })
    }

    pub fn frame(&self, n: usize) -> &Frame {
        &self.frames[n - self.first]
    }

    pub fn clock(&self, domain: &str, n: usize) -> Value {
        let (triggered, action) = self.frame(n).ticks[domain];
        let Domain {
            clock, edge, reset, ..
        } = &self.design.domains[domain];
        let polarity = match edge {
            Edge::Rising => "rising",
            Edge::Falling => "falling",
            Edge::Both => "both",
        };
        let mode = match action {
            ClockAction::Hold => "hold",
            ClockAction::Capture => "capture",
            ClockAction::Reset => "reset",
        };
        let mut result = json!({"sample":n,"clock":clock,"domain":domain,"edge":polarity,"triggered":triggered,"action":mode});
        if let Some(reset) = reset {
            let signal = &self.frame(n).after.signals[self.names[reset.as_str()]];
            result["reset"] = json!({"path":reset,"value":value(signal,1)});
        }
        result
    }

    pub fn clocks(&self, n: usize) -> Vec<Value> {
        self.frame(n)
            .ticks
            .keys()
            .map(|domain| self.clock(domain, n))
            .collect()
    }

    pub fn latest(&self, domain: &str, through: usize) -> Option<usize> {
        (self.first..=through)
            .rev()
            .find(|&n| self.frame(n).action(domain) != ClockAction::Hold)
    }

    pub fn boundary(&self) -> &'static str {
        if self.first == 1 {
            "initial_state"
        } else {
            "history"
        }
    }
}
