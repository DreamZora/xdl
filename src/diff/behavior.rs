//! Compare observations, not declarations. Keep the raw trace, any requested
//! fixed shift, and the sequence of accepted transactions independent.
mod align;
mod bundle;
mod samples;

use crate::DesignArgs;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::io::{BufRead, BufReader, Read};
use xumi::project::Build;

pub(super) use bundle::replay;

#[derive(Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Rules {
    events: bool,
    outputs: BTreeSet<String>,
    state: BTreeSet<String>,
    delays: BTreeMap<String, i64>,
    transactions: Vec<String>,
    clock: Option<String>,
}

#[derive(Default)]
pub(super) struct DiffOptions {
    rules: Rules,
    stimulus: Option<String>,
    capture: Option<String>,
    replay: Option<String>,
    bindings: Option<[bundle::Bindings; 2]>,
}

impl DiffOptions {
    pub(super) fn option(
        &mut self,
        arg: &str,
        mut take: impl FnMut() -> Result<String, String>,
    ) -> Result<bool, String> {
        match arg {
            "--sim" | "--events" if self.stimulus.is_none() => {
                self.rules.events = arg == "--events";
                self.stimulus = Some(take()?);
            }
            "--observe" => {
                if !self.rules.outputs.insert(take()?) {
                    return Err("E_DIFF: duplicate --observe pin".into());
                }
            }
            "--state" => {
                if !self.rules.state.insert(take()?) {
                    return Err("E_DIFF: duplicate --state path".into());
                }
            }
            "--delay" => {
                let item = take()?;
                let (pin, n) = item
                    .split_once('=')
                    .ok_or("E_DIFF: expected --delay PIN=N")?;
                let shift = n
                    .parse::<i64>()
                    .map_err(|_| format!("E_DIFF: invalid edge count {n}"))?;
                if self.rules.delays.insert(pin.to_owned(), shift).is_some() {
                    return Err(format!("E_DIFF: duplicate --delay {pin}"));
                }
            }
            "--transaction" => {
                let channel = take()?;
                if self.rules.transactions.contains(&channel) {
                    return Err(format!("E_DIFF: duplicate --transaction {channel}"));
                }
                self.rules.transactions.push(channel);
            }
            "--clock" if self.rules.clock.is_none() => self.rules.clock = Some(take()?),
            "--capture" if self.capture.is_none() => self.capture = Some(take()?),
            "--replay-bundle" if self.replay.is_none() => self.replay = Some(take()?),
            "--sim" | "--events" | "--clock" | "--capture" | "--replay-bundle" => {
                return Err(format!("E_DIFF: duplicate or conflicting {arg}"))
            }
            _ => return Ok(false),
        }
        Ok(true)
    }

    pub(super) fn bind(&mut self, sides: [&DesignArgs; 2]) -> Result<(), String> {
        if self.replay.is_some() {
            if self.stimulus.is_some() || self.rules != Rules::default() || self.capture.is_some() {
                return Err(
                    "E_DIFF: --replay-bundle supplies the stimulus and observation rules".into(),
                );
            }
        } else if self.stimulus.is_none()
            && (self.rules != Rules::default() || self.capture.is_some())
        {
            return Err("E_DIFF: expected --sim FILE or --events FILE".into());
        }
        if self.capture.is_some() || self.replay.is_some() {
            if sides.iter().any(|s| !s.package_dirs.is_empty()) {
                return Err("E_BUNDLE: cannot freeze extension packages".into());
            }
            self.bindings = Some(sides.map(bundle::Bindings::new));
        }
        Ok(())
    }

    pub(super) fn compare(
        &self,
        old: &Build,
        new: &Build,
        report: &mut Value,
    ) -> Result<(), String> {
        if let Some(path) = &self.replay {
            let [before, _] = self.bindings.as_ref().unwrap();
            report["behavior"] = bundle::check_edit(path, old, new, before)?;
        } else if let Some(path) = &self.stimulus {
            let mut input: Box<dyn BufRead> = if path == "-" {
                Box::new(std::io::stdin().lock())
            } else {
                let file = std::fs::File::open(path).map_err(|e| format!("{path}: E_IO: {e}"))?;
                Box::new(BufReader::new(file))
            };
            // Stream ordinary comparisons. Capture also retains unconsumed
            // rows after a diagnostic so a repaired design can replay them.
            let result = if let Some(dest) = &self.capture {
                if std::path::Path::new(dest).exists() {
                    return Err(format!("E_BUNDLE: capture requires a new path: {dest}"));
                }
                let mut text = String::new();
                input
                    .read_to_string(&mut text)
                    .map_err(|e| format!("{path}: E_IO: {e}"))?;
                let result = samples::run(old, new, &self.rules, text.as_bytes());
                if !result.as_ref().is_ok_and(|r| r["different"] == false) {
                    let [before, after] = self.bindings.as_ref().unwrap();
                    bundle::save(
                        dest,
                        [(before, old), (after, new)],
                        &self.rules,
                        text,
                        &result,
                    )?;
                }
                result
            } else {
                samples::run(old, new, &self.rules, input)
            };
            report["behavior"] = result?;
        }
        Ok(())
    }
}

#[derive(Default)]
struct Stats {
    compared: usize,
    differences: usize,
    unknown: usize,
    first: Option<Value>,
}

impl Stats {
    fn record(&mut self, different: bool, unknown: bool, first: impl FnOnce() -> Value) {
        self.compared += 1;
        self.unknown += usize::from(unknown);
        if different {
            self.differences += 1;
            self.first.get_or_insert_with(first);
        }
    }

    fn report(&self) -> Value {
        let status = if self.differences > 0 {
            "different"
        } else if self.unknown > 0 {
            "unknown"
        } else if self.compared == 0 {
            "untriggered"
        } else {
            "matching"
        };
        json!({"status":status,"compared":self.compared,"differences":self.differences,
               "unknown":self.unknown,"first_difference":self.first})
    }
}

pub(super) fn render(out: &mut String, b: &Value) {
    if let Some(error) = b["error"].as_str() {
        writeln!(out, "Reproduced simulation failure: {error}").unwrap();
        return;
    }
    writeln!(
        out,
        "Behavior: {} rows, {} (interpreter, finite replay only)",
        b["rows"],
        b["mode"].as_str().unwrap()
    )
    .unwrap();
    let mut show = |label: &str, group: &Value| {
        writeln!(
            out,
            "  {label}: {} ({} compared, {} differences, {} unknown)",
            group["status"].as_str().unwrap(),
            group["compared"],
            group["differences"],
            group["unknown"]
        )
        .unwrap();
        for (label, field) in [
            ("first", "first_difference"),
            ("unmatched", "first_unmatched"),
            ("unknown control", "first_unknown_control"),
        ] {
            if !group[field].is_null() {
                writeln!(out, "    {label}: {}", group[field]).unwrap();
            }
        }
    };
    for key in ["before", "after", "state"] {
        if key != "state" || b["state"]["compared"] != 0 {
            show(key, &b[key]);
        }
    }
    for (pin, delay) in b["delays"].as_object().unwrap() {
        show(
            &format!(
                "delay {pin}={} edges ({} unpaired)",
                delay["edges"], delay["tail"]
            ),
            delay,
        );
    }
    for channel in b["transactions"].as_array().unwrap() {
        show(
            &format!(
                "{} (old {}, new {}, shifted {})",
                channel["channel"].as_str().unwrap(),
                channel["old"],
                channel["new"],
                channel["shifted"]
            ),
            channel,
        );
    }
}
