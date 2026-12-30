use super::{invalid, lookup, Config, Graph, Options};
use crate::session::v1::Inspection;
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

pub(super) struct Difference {
    sample: usize,
    phase: &'static str,
    signal: String,
    expected: Value,
    actual: Value,
    bits: Option<BigUint>,
}

impl Difference {
    fn key(&self) -> (usize, &str, &str) {
        (self.sample, self.phase, &self.signal)
    }

    fn row(&self) -> Value {
        json!({"sample":self.sample,"phase":self.phase,"signal":self.signal,"expected":self.expected,
            "actual":self.actual,"bits":self.bits.as_ref().map(|m|format!("{m:#x}"))})
    }
}

fn numeric(v: &Value) -> BigUint {
    v.to_string()
        .parse()
        .expect("validated unsigned port value")
}

pub(super) fn mask(expected: &Value, actual: &Value) -> Option<BigUint> {
    (!expected.is_null() && !actual.is_null()).then(|| numeric(expected) ^ numeric(actual))
}

pub(super) fn summarize(
    cfg: &Config,
    inspection: &Inspection,
    graph: &Graph,
    report: &mut Value,
) -> Result<Vec<Difference>, Value> {
    let mut errors = Vec::new();
    let mut observations = 0;
    let mut unknown = 0;
    let mut by_pin = BTreeMap::<_, usize>::new();
    let index = if cfg.events { "event" } else { "sample" };
    let n = inspection.rows.len();
    let trace = &inspection.trace;
    if trace.len() != n + 1 || trace[n]["status"] != "ok" || trace[n][format!("{index}s")] != n {
        return Err(invalid("incomplete replay"));
    }
    for (i, (row, actual)) in inspection.rows.iter().zip(trace).enumerate() {
        if actual[index] != i + 1 {
            return Err(invalid("sample out of order"));
        }
        for (phase, field) in [("before", "before"), ("after", "expect")] {
            let Some(expect) = row[field].as_object() else {
                continue;
            };
            for (pin, want) in expect {
                let got = &actual[phase][pin];
                observations += 1;
                let projected = want.is_null() || got.is_null();
                unknown += usize::from(projected);
                if want != got {
                    *by_pin.entry(pin).or_default() += 1;
                    errors.push(Difference {
                        sample: i + 1,
                        phase,
                        signal: pin.clone(),
                        expected: want.clone(),
                        actual: got.clone(),
                        bits: mask(want, got),
                    });
                }
            }
        }
    }
    if observations == 0 {
        return Err(invalid("no expected observations"));
    }
    // V1 reports the first port in declaration order. Full-trace maps are
    // lexicographic, so select the same witness among simultaneous differences.
    if let Some(first) = errors.first() {
        let ev = &inspection.diagnostic["event"];
        let pos = errors
            .iter()
            .position(|d| {
                d.sample == first.sample
                    && d.phase == first.phase
                    && ev["kind"] == index
                    && ev["index"] == d.sample
                    && ev["phase"] == d.phase
                    && ev["signal"] == d.signal
                    && ev["expected"] == d.expected
                    && ev["actual"] == d.actual
            })
            .ok_or_else(|| invalid("first V1 difference disagrees with the complete replay"))?;
        errors[..=pos].rotate_right(1);
    } else if !inspection.diagnostic.is_null() {
        return Err(invalid("V1 mismatch absent from complete replay"));
    }
    report["samples"] = json!(n);
    report["observations"] = json!(observations);
    report["differences"] = json!(errors.len());
    report["first"] = json!(errors.first().map(Difference::row));
    report["by_pin"] = json!(by_pin);
    if cfg.events {
        report["mode"] = json!("events");
        report["projected_unknown"] = json!(unknown);
        report["first_event_differences"] = Value::Array(
            errors
                .iter()
                .take_while(|d| d.sample == errors[0].sample)
                .map(Difference::row)
                .collect(),
        );
    }
    explain(cfg, &inspection.ir, graph, &errors, report).map_err(invalid)?;
    Ok(errors)
}

fn hex_mask(v: &Value) -> BigUint {
    BigUint::parse_bytes(&v.as_str().unwrap().as_bytes()[2..], 16).expect("trace mask")
}

fn explain(
    cfg: &Config,
    ir: &Value,
    graph: &Graph,
    errors: &[Difference],
    report: &mut Value,
) -> Result<(), String> {
    let mut pins = BTreeSet::new();
    let mut masks = BTreeSet::new();
    let mut cases = Vec::new();
    let mut other = Vec::new();
    for d in errors {
        let pin = (d.phase, &d.signal);
        if masks.insert((pin, &d.bits)) {
            if pins.insert(pin) {
                cases.push(d);
            } else {
                other.push(d);
            }
        }
    }
    cases.extend(other);
    report["omitted_groups"] = json!(cases.len().saturating_sub(cfg.witnesses));
    let mut drivers = json!({});
    let mut witnesses = Vec::new();
    for (i, d) in cases.into_iter().take(cfg.witnesses).enumerate() {
        let trace = graph.trace(
            &d.signal,
            d.sample,
            d.phase,
            Options {
                expected: Some(&d.expected),
                actual: Some(&d.actual),
                ..cfg.query()
            },
        )?;
        let rows = trace["rows"].as_array().unwrap();
        let mut example = d.row();
        example["stops"] = trace["stopped"].clone();
        example["rows"] = json!(rows.len());
        if cfg.events {
            example["active"] = trace["active"].clone();
        }
        witnesses.push(example);
        let id = i.to_string();
        for row in rows {
            let Some(driver) = row.get("driver") else {
                continue;
            };
            let path = row["path"].as_str().unwrap();
            if drivers.get(path).is_none() {
                drivers[path] = json!({"driver":driver,"expression_lines":lookup::driver_lines(ir,path,row),"witness_bits":{}});
            }
            let candidate = &mut drivers[path];
            if let Some(event) = row.get("driver_event") {
                let entry = &mut candidate["driver_events"][&id];
                if entry.is_null() {
                    *entry = json!([]);
                }
                let events = entry.as_array_mut().unwrap();
                if !events.contains(event) {
                    events.push(event.clone());
                }
            }
            let target = &mut candidate["witness_bits"][&id];
            let mut bits = hex_mask(&row["bits"]);
            if !target.is_null() {
                bits |= hex_mask(target);
            }
            *target = json!(format!("{bits:#x}"));
        }
    }
    report["possible_drivers"] = drivers;
    report["witnesses"] = Value::Array(witnesses);
    Ok(())
}

#[derive(Default)]
struct Count {
    count: u64,
    first: Value,
}

impl Count {
    fn add(&mut self, d: &Difference) {
        if self.count == 0 {
            self.first = d.row();
        }
        self.count += 1;
    }
    fn bits(&mut self, d: &Difference, mask: BigUint) {
        if mask.bits() == 0 {
            return;
        }
        if self.count == 0 {
            self.first = json!({"sample":d.sample,"phase":d.phase,"signal":d.signal,"bits":format!("{mask:#x}")});
        }
        self.count += mask.count_ones();
    }
    fn report(self) -> Value {
        json!({"count":self.count,"first":self.first})
    }
}

pub(super) fn compare(
    old: &[Difference],
    new: &[Difference],
    witnesses: &Value,
    summary: &mut Value,
) {
    let before: BTreeMap<_, _> = old.iter().map(|d| (d.key(), d)).collect();
    let after: BTreeMap<_, _> = new.iter().map(|d| (d.key(), d)).collect();
    let mut changed = 0;
    let mut resolved = Count::default();
    let mut remaining = Count::default();
    let mut introduced = Count::default();
    let mut fixed_bits = Count::default();
    let mut common_bits = Count::default();
    let mut new_bits = Count::default();
    let mut unknown = 0;
    // Traverse each version in its own sample, phase and pin order. A new
    // bit error can precede every mismatch in the original trace.
    for d in old {
        let now = after.get(&d.key());
        if now.is_none() {
            resolved.add(d);
        }
        let b = now.map_or(Some(&BigUint::ZERO), |v| v.bits.as_ref());
        if let (Some(a), Some(b)) = (&d.bits, b) {
            fixed_bits.bits(d, a ^ (a & b));
        } else {
            unknown += 1;
        }
    }
    for d in new {
        let previous = before.get(&d.key());
        if let Some(was) = previous {
            remaining.add(d);
            changed += usize::from(was.actual != d.actual);
        } else {
            introduced.add(d);
            unknown += usize::from(d.bits.is_none());
        }
        let a = previous.map_or(Some(&BigUint::ZERO), |v| v.bits.as_ref());
        if let (Some(a), Some(b)) = (a, &d.bits) {
            let common = a & b;
            new_bits.bits(d, b ^ &common);
            common_bits.bits(d, common);
        }
    }
    summary["resolved"] = resolved.report();
    summary["remaining"] = remaining.report();
    summary["introduced"] = introduced.report();
    summary["changed_but_wrong"] = json!(changed);
    let fixed: Vec<_> = witnesses
        .as_array()
        .unwrap()
        .iter()
        .enumerate()
        .filter_map(|(i, w)| {
            let key = (
                w["sample"].as_u64().unwrap() as usize,
                w["phase"].as_str().unwrap(),
                w["signal"].as_str().unwrap(),
            );
            (!after.contains_key(&key)).then_some(i)
        })
        .collect();
    summary["resolved_witnesses"] = json!(fixed);

    summary["bits"] = json!({"resolved":fixed_bits.report(),"remaining":common_bits.report(),
        "introduced":new_bits.report(),"unknown_observations":unknown});
}
