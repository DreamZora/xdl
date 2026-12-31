//! Bind one immutable verification program to each occurrence in the
//! checked hierarchy. The observed design is private to this run.
use super::monitor::{number, Monitor, Source, Status};
use super::*;
use crate::ir::{Domain, Role};
use crate::sim::{Observed, Sample, Values};
use crate::{Error, Result};
use std::collections::BTreeSet;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sampling {
    Sim,
    Events,
    Orc,
    OrcEvents,
}

struct Instance<'a> {
    symbol: &'a str,
    path: String,
    domains: BTreeMap<&'a str, &'a Domain>,
    controls: BTreeMap<&'a str, &'a str>,
}

fn known(sample: Sample) -> (Observed, Observed) {
    let convert = |values: Values| values.into_iter().map(|(k, v)| (k, Some(v))).collect();
    (
        convert(sample.before.unwrap_or_default()),
        convert(sample.after),
    )
}

impl Build {
    fn monitors(&self, probes: &mut BTreeSet<String>) -> Result<Vec<Monitor<'_>>> {
        // Bound the expansion before traversing an exponential hierarchy.
        // Ignore branches without verification users.
        let mut sizes = BTreeMap::new();
        for symbol in &self.order {
            let definition = &self.definitions[symbol];
            let mut records = 0usize;
            for block in &definition.verification {
                records = records.saturating_add(block.expressions.len() + block.rules.len());
                for signal in &block.signals {
                    records = records.saturating_add(1 + signal.history);
                }
            }
            for call in &definition.design.instances {
                let child = sizes[&call.definition];
                if child != 0 {
                    records = records.saturating_add(child + 1);
                }
            }
            if records > 1 << 20 {
                return Err(Error::new(
                    definition.design.at,
                    "E_LIMIT",
                    "verification expansion exceeds 1048576 records",
                ));
            }
            sizes.insert(symbol, records);
        }
        let root = &self.root().design;
        if sizes[&self.top] == 0 {
            return Err(Error::new(
                root.at,
                "E_VERIFY",
                "no verify block in this design",
            ));
        }
        let mut stack = vec![Instance {
            symbol: &self.top,
            path: self.top.clone(),
            domains: root.domains.iter().map(|(k, v)| (k.as_str(), v)).collect(),
            controls: root
                .signals
                .iter()
                .filter(|s| matches!(s.role, Role::Input))
                .map(|s| (s.name.as_str(), s.name.as_str()))
                .collect(),
        }];
        let mut monitors = Vec::new();
        while let Some(site) = stack.pop() {
            let definition = &self.definitions[site.symbol];
            for block in &definition.verification {
                let taps = block
                    .signals
                    .iter()
                    .map(|s| {
                        if let Some(pin) = site.controls.get(s.pin.as_str()) {
                            Source::Input((*pin).into())
                        } else {
                            let path = format!("{}.{}", site.path, s.pin);
                            probes.insert(path.clone());
                            Source::Probe(path)
                        }
                    })
                    .collect();
                monitors.push(Monitor::new(
                    block,
                    site.path.clone(),
                    &definition.design,
                    site.domains[block.domain.as_str()],
                    taps,
                ));
            }
            for call in definition.design.instances.iter().rev() {
                if sizes[&call.definition] == 0 {
                    continue;
                }
                stack.push(Instance {
                    path: format!("{}.{}", site.path, call.name),
                    symbol: &call.definition,
                    domains: call
                        .domains
                        .iter()
                        .map(|(key, bound)| (key.as_str(), site.domains[bound.as_str()]))
                        .collect(),
                    controls: call
                        .controls
                        .iter()
                        .map(|(key, bound)| (key.as_str(), site.controls[bound.as_str()]))
                        .collect(),
                });
            }
        }
        Ok(monitors)
    }

    /// A failed assumption never discards a stimulus or suppresses another
    /// rule in the trace. Replay always starts with fresh per-instance state.
    pub fn verify_vectors(
        &self,
        mode: Sampling,
        rows: impl IntoIterator<Item = Result<Values>>,
    ) -> Result<Value> {
        let mut probes = BTreeSet::new();
        let monitors = self.monitors(&mut probes)?;
        let plan = self.probed_simulation_plan(&probes.into_iter().collect::<Vec<_>>())?;
        match mode {
            Sampling::Events => {
                let mut sim = plan.event_interpreter()?;
                self.run_monitors(mode, rows, monitors, |inputs| sim.event_phases(inputs))
            }
            Sampling::Sim => {
                let mut sim = plan.interpreter()?;
                self.run_monitors(mode, rows, monitors, |inputs| sim.step(inputs).map(known))
            }
            #[cfg(feature = "llvm-orc")]
            Sampling::Orc => {
                let mut sim = plan.orc()?;
                self.run_monitors(mode, rows, monitors, |inputs| sim.step(inputs).map(known))
            }
            #[cfg(feature = "llvm-orc")]
            Sampling::OrcEvents => {
                let mut sim = plan.orc_events()?;
                self.run_monitors(mode, rows, monitors, |inputs| sim.event_phases(inputs))
            }
            #[cfg(not(feature = "llvm-orc"))]
            Sampling::Orc | Sampling::OrcEvents => Err(Error::new(
                plan.design().at,
                "E_TARGET",
                "ORC requires a build with --features llvm-orc",
            )),
        }
    }

    fn run_monitors(
        &self,
        mode: Sampling,
        rows: impl IntoIterator<Item = Result<Values>>,
        mut monitors: Vec<Monitor<'_>>,
        mut step: impl FnMut(&Values) -> Result<(Observed, Observed)>,
    ) -> Result<Value> {
        let events = matches!(mode, Sampling::Events | Sampling::OrcEvents);
        let mut trace = Vec::new();
        for row in rows {
            let inputs = row?;
            let index = trace.len() + 1;
            let (before, after) = step(&inputs).map_err(|mut e| {
                e.message = format!("row {index}: {}", e.message);
                e
            })?;
            for monitor in &mut monitors {
                let outputs = match monitor.block.phase {
                    Phase::Before => &before,
                    Phase::After => &after,
                };
                monitor.observe(index, events, &inputs, outputs)?;
            }
            trace.push(inputs);
        }
        let rows = trace.len();
        if rows == 0 {
            return Err(Error::new(
                self.root().design.at,
                "E_VECTOR",
                "empty vector stream",
            ));
        }
        let mut status = Status::Covered;
        let mut rules = Vec::new();
        for monitor in monitors {
            for (result, rule) in monitor.reports(rows) {
                status = status.max(result);
                rules.push(rule);
            }
        }
        let first = rules
            .iter()
            .map(|r| &r["first"])
            .filter(|v| !v.is_null())
            .min_by_key(|v| {
                let priority = match v["status"].as_str() {
                    Some("unknown") => 1,
                    Some("truncated") => 2,
                    _ => 0,
                };
                (
                    priority,
                    v["row"].as_u64(),
                    v["status"] != "failed",
                    v["phase"] != "before",
                )
            })
            .unwrap_or(&Value::Null);
        let replay: Vec<_> = trace
            .into_iter()
            .take(first["row"].as_u64().unwrap_or(0) as usize)
            .map(|inputs| {
                let pins: BTreeMap<_, _> =
                    inputs.into_iter().map(|(k, v)| (k, number(&v))).collect();
                json!({"inputs":pins})
            })
            .collect();
        Ok(json!({
            "format":"xumi-verification-result-v1", "top": self.top, "rows": rows, "rules":rules,
            "engine": if matches!(mode, Sampling::Orc | Sampling::OrcEvents) { "orc" } else { "interpreter" },
            "mode": if events { "events" } else { "sim" },
            "status":status,"first": first, "replay": replay
        }))
    }
}
