//! Validate the complete event schedule once. Its in-memory size depends
//! on the number of phases and ports, not the elapsed simulation time.
use super::super::{
    drive::{Drive, Phase},
    plan::{Condition, Cross, Point, Ports, RawCross, RawScore, Score},
};
use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};
use xumi::ir::{Design, Role, Type};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct File {
    version: usize,
    #[serde(default)]
    seed: u64,
    #[serde(default)]
    trace: bool,
    clock: BTreeMap<String, Clock>,
    phase: Vec<Block>,
    #[serde(default)]
    driver: BTreeMap<String, toml::Table>,
    #[serde(default)]
    score: Vec<toml::Table>,
    #[serde(default)]
    cross: Vec<toml::Table>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Clock {
    pub period: usize,
    pub high: usize,
    #[serde(default = "one")]
    pub first: usize,
}

fn one() -> usize {
    1
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Block {
    ticks: usize,
    #[serde(default)]
    drive: toml::Table,
    #[serde(default, rename = "use")]
    drivers: Vec<String>,
    #[serde(default)]
    stop: Vec<String>,
    on: Option<String>,
    expect: Option<toml::Table>,
    until: Option<toml::Table>,
}

pub(super) struct Plan {
    pub seed: u64,
    pub trace: bool,
    pub clocks: Vec<(String, Clock)>,
    pub phases: Vec<Segment>,
    pub scores: Vec<Transaction>,
    pub crosses: Vec<(Option<Edge>, Cross)>,
}

pub(super) struct Segment {
    pub ticks: usize,
    pub drive: Phase,
    pub fixed: bool,
    pub stopped: Vec<bool>,
    pub on: Option<Edge>,
    pub expect: Option<Condition>,
    pub until: Option<Condition>,
    // Output positions in the event engine's settled slots. Streaming a
    // fixed drive with only after checks needs neither phase snapshots
    // nor a freshly allocated pin map per tick.
    pub slots: Option<Vec<usize>>,
}

pub(super) struct Transaction {
    pub accept: Edge,
    pub deliver: Edge,
    pub score: Score,
    pub timeout: Option<usize>,
    pub entry_bytes: usize,
}

#[derive(Clone, Copy, PartialEq)]
pub(super) struct Edge {
    pub index: usize,
    pub rising: bool,
}

fn edge(text: &str, names: &BTreeMap<&str, usize>) -> Result<Edge, String> {
    let (direction, clock) = text
        .strip_suffix(')')
        .and_then(|s| s.split_once('('))
        .filter(|(d, _)| matches!(*d, "falling" | "rising"))
        .ok_or_else(|| format!("expected rising(clock) or falling(clock), got {text:?}"))?;
    Ok(Edge {
        index: *names
            .get(clock)
            .ok_or_else(|| format!("unknown clock {clock:?}"))?,
        rising: direction == "rising",
    })
}

fn unique<'a>(seen: &mut BTreeSet<&'a str>, name: &'a str) -> Result<(), String> {
    if name.is_empty() || !seen.insert(name) {
        return Err(format!("empty or duplicate name {name:?}"));
    }
    Ok(())
}

impl Plan {
    pub fn bind(data: toml::Value, design: &Design) -> Result<Self, String> {
        let file: File = data.try_into().map_err(|e| e.to_string())?;
        if file.version != 2 {
            return Err("expected version=2 for explicit-clock plans".into());
        }
        let clocks = file.clock.into_iter().collect::<Vec<_>>();
        let names: BTreeMap<_, _> = clocks
            .iter()
            .enumerate()
            .map(|(i, (name, _))| (name.as_str(), i))
            .collect();
        let required: BTreeSet<_> = design
            .signals
            .iter()
            .filter(|s| matches!(s.role, Role::Input) && s.ty == Type::Clock)
            .map(|s| s.name.as_str())
            .collect();
        if required.is_empty() || !required.iter().copied().eq(names.keys().copied()) {
            return Err(format!(
                "clock entries must match the nonempty clock inputs {required:?}"
            ));
        }
        for (name, clock) in &clocks {
            if clock.first == 0 || clock.high == 0 || clock.high >= clock.period {
                return Err(format!(
                    "clock {name}: require first > 0 and 0 < high < period"
                ));
            }
        }
        if file.phase.is_empty()
            || (file.score.is_empty()
                && file.cross.is_empty()
                && file
                    .phase
                    .iter()
                    .all(|p| p.expect.is_none() && p.until.is_none()))
        {
            return Err("expected phases and at least one expect, until, score or cross".into());
        }
        let ports = Ports::new(design);
        let mut scores = Vec::new();
        for (i, mut fields) in file.score.into_iter().enumerate() {
            let mut trigger = |key: &str| {
                let text = fields
                    .remove(key)
                    .ok_or_else(|| format!("score {}: missing {key}", i + 1))?;
                edge(text.as_str().ok_or("expected clock edge string")?, &names)
            };
            let accept = trigger("accept_on")?;
            let deliver = trigger("deliver_on")?;
            let timeout = fields
                .remove("timeout")
                .map(|value| {
                    value
                        .as_integer()
                        .and_then(|n| usize::try_from(n).ok())
                        .filter(|&n| n > 0)
                        .ok_or("expected positive timeout in ticks")
                })
                .transpose()?;
            let raw: RawScore = fields.try_into().map_err(|e| e.to_string())?;
            let score = raw
                .bind(&ports)
                .map_err(|e| format!("score {}: {e}", i + 1))?;
            let entry_bytes = score.expected.iter().fold(64usize, |sum, pin| {
                sum.saturating_add(32 + pin.width.div_ceil(8))
            });
            scores.push(Transaction {
                accept,
                deliver,
                timeout,
                score,
                entry_bytes,
            });
        }
        let mut crosses = Vec::new();
        for (i, mut fields) in file.cross.into_iter().enumerate() {
            let on = fields
                .remove("on")
                .map(|value| edge(value.as_str().ok_or("expected cross clock edge")?, &names))
                .transpose()?;
            let raw: RawCross = fields.try_into().map_err(|e| e.to_string())?;
            let cross = raw
                .bind(&ports)
                .map_err(|e| format!("cross {}: {e}", i + 1))?;
            crosses.push((on, cross));
        }
        let mut seen = BTreeSet::new();
        for rule in &scores {
            unique(&mut seen, &rule.score.name)?;
        }
        let mut seen = BTreeSet::new();
        for (_, rule) in &crosses {
            unique(&mut seen, &rule.name)?;
        }

        let outputs: BTreeMap<_, _> = design
            .signals
            .iter()
            .filter(|s| matches!(s.role, Role::Output { .. }))
            .enumerate()
            .map(|(i, s)| (s.name.as_str(), i))
            .collect();
        let mut phases = Vec::new();
        let mut count = 0usize;
        let mut used = BTreeSet::new();
        for (i, mut p) in file.phase.into_iter().enumerate() {
            let n = i + 1;
            count = count
                .checked_add(p.ticks)
                .filter(|&t| t <= (1 << 30) && p.ticks > 0)
                .ok_or_else(|| {
                    format!("phase {n}: expected positive ticks within total work budget")
                })?;
            let mut stopped = vec![false; clocks.len()];
            for name in p.stop {
                let k = *names
                    .get(name.as_str())
                    .ok_or_else(|| format!("phase {n}: unknown stopped clock {name}"))?;
                if std::mem::replace(&mut stopped[k], true) {
                    return Err(format!("phase {n}: duplicate stop {name}"));
                }
            }
            let on = p.on.as_deref().map(|s| edge(s, &names)).transpose()?;
            let check = |rule: &toml::Table| {
                Condition::bind(&ports, rule, false).map_err(|e| format!("phase {n}: {e}"))
            };
            let expect = p.expect.as_ref().map(check).transpose()?;
            let until = p.until.as_ref().map(check).transpose()?;
            if on.is_some() && expect.is_none() && until.is_none() {
                return Err(format!("phase {n}: on needs an expect or until condition"));
            }
            // A named driver is a reusable set of simultaneous assignments,
            // never an override. Rebind it in the phase where it runs so
            // the first tick still rejects feedback through a group.
            for name in p.drivers {
                let Some(group) = file.driver.get(&name) else {
                    return Err(format!("phase {n}: unknown driver {name:?}"));
                };
                if group.is_empty() || name.is_empty() {
                    return Err(format!("phase {n}: empty driver {name:?}"));
                }
                for (pin, raw) in group {
                    if p.drive.insert(pin.clone(), raw.clone()).is_some() {
                        return Err(format!("phase {n}: duplicate drive for {pin} in {name}"));
                    }
                }
                used.insert(name);
            }
            for name in ports.inputs.keys() {
                if !p.drive.contains_key(*name) {
                    return Err(format!("phase {n}: missing input {name}"));
                }
            }
            let mut drivers = Vec::new();
            for (name, raw) in p.drive {
                if names.contains_key(name.as_str()) {
                    return Err(format!("phase {n}: duplicate drive for clock {name}"));
                }
                let width = *ports
                    .inputs
                    .get(name.as_str())
                    .ok_or_else(|| format!("phase {n}: unknown input {name}"))?;
                let drive = Drive::bind(&ports, &raw, width, i == 0)
                    .map_err(|e| format!("phase {n} drive.{name}: {e}"))?;
                drivers.push((name, drive));
            }
            let fixed = drivers.iter().all(|(_, d)| matches!(d, Drive::Fixed(_)));
            phases.push(Segment {
                ticks: p.ticks,
                drive: Phase(drivers),
                fixed,
                stopped,
                on,
                expect,
                until,
                slots: None,
            });
        }
        if let Some(name) = file.driver.keys().find(|name| !used.contains(*name)) {
            return Err(format!("unused driver {name:?}"));
        }
        if file.trace {
            let cost = design
                .signals
                .iter()
                .filter(|s| matches!(s.role, Role::Input | Role::Output { .. }))
                .fold(128usize, |size, pin| {
                    size.saturating_add(2 * (64 + pin.name.len() + pin.ty.width().div_ceil(2)))
                });
            if count > 100_000 || count.saturating_mul(cost) > 64 << 20 {
                return Err("full trace exceeds 100000 ticks or 64 MiB; use trace=false".into());
            }
        }
        if !file.trace && scores.is_empty() && crosses.is_empty() && phases.iter().all(|p| p.fixed)
        {
            for phase in &mut phases {
                if phase.until.is_none() {
                    phase.slots = phase
                        .expect
                        .iter()
                        .flat_map(|cond| &cond.0)
                        .map(|(pin, _)| {
                            matches!(pin.phase, Point::After).then(|| outputs[pin.name.as_str()])
                        })
                        .collect();
                }
            }
        }
        Ok(Self {
            seed: file.seed,
            trace: file.trace,
            clocks,
            phases,
            scores,
            crosses,
        })
    }
}
