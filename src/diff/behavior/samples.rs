use super::{align::Alignment, Rules, Stats};
use crate::vectors::{numbers, Event, Pin, Pins, Row};
use num_bigint::BigUint;
use num_traits::One;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::io::BufRead;
use xumi::ir::{Design, Role, Signal};
use xumi::project::Build;
use xumi::sim::{memory::Bits, EventInterpreter, Interpreter, Observed, ObservedBits, Values};

type Ports<'a> = BTreeMap<&'a str, &'a Signal>;
type Word = Bits<BigUint>;

pub(super) fn unknown(value: &Word, width: usize) -> bool {
    value.known.count_ones() != width as u64
}

pub(super) fn display(value: &Word, width: usize) -> Value {
    if unknown(value, width) {
        json!({"width":width,"value":value.value.json(),"known":value.known.json()})
    } else {
        value.value.json()
    }
}

fn diagnostic(side: &str, design: &Design, e: xumi::Error) -> String {
    format!(
        "{side}: {}:{}:{}: {}: {} (end column {})",
        e.source.as_deref().unwrap_or(&design.source),
        e.at.line,
        e.at.column,
        e.code,
        e.message,
        e.at.end_column
    )
}

struct Sample {
    before: Option<ObservedBits>,
    after: ObservedBits,
}

enum Engine<'a> {
    Steps(Box<Interpreter<'a>>),
    Events(Box<EventInterpreter<'a>>),
}

impl<'a> Engine<'a> {
    fn new(d: &'a Design, events: bool) -> xumi::Result<Self> {
        Ok(if events {
            Self::Events(Box::new(EventInterpreter::new(d)?))
        } else {
            Self::Steps(Box::new(Interpreter::new(d)?))
        })
    }

    fn sample(&mut self, inputs: &Values) -> xumi::Result<Sample> {
        match self {
            Self::Steps(engine) => {
                let sample = engine.step(inputs)?;
                let bits = |mut values: Values| {
                    engine
                        .outputs()
                        .map(|s| {
                            let value = values.remove(&s.name).unwrap();
                            (
                                s.name.clone(),
                                Bits {
                                    value,
                                    known: (BigUint::one() << s.ty.width()) - 1u32,
                                },
                            )
                        })
                        .collect()
                };
                Ok(Sample {
                    before: sample.before.map(bits),
                    after: bits(sample.after),
                })
            }
            Self::Events(engine) => {
                let (before, after) = engine.event_bits_phases(inputs)?;
                Ok(Sample {
                    before: Some(before),
                    after,
                })
            }
        }
    }
}

struct Stimulus {
    inputs: Values,
    before: Option<Observed>,
    expect: Option<Observed>,
}

impl Stimulus {
    fn decode(line: &str, events: bool) -> Result<Self, String> {
        if !line.trim_start().starts_with('{') {
            return Err("E_VECTOR: expected a JSON object".into());
        }
        let invalid = |e: serde_json::Error| format!("E_VECTOR: {e}");
        if events {
            let row: Event = serde_json::from_str(line).map_err(invalid)?;
            Ok(Self {
                inputs: row.inputs.0,
                before: None,
                expect: row.expect.map(|pins| pins.0),
            })
        } else {
            let row: Row = serde_json::from_str(line).map_err(invalid)?;
            let known = |Pins(pins): Pins| {
                pins.into_iter()
                    .map(|(pin, value)| (pin, Some(value)))
                    .collect()
            };
            Ok(Self {
                inputs: row.inputs.0,
                before: row.before.map(known),
                expect: row.expect.map(known),
            })
        }
    }

    // Existing vectors describe OLD, even if NEW intentionally adds a cycle.
    // Check its whole external interface; never require internal probes here.
    fn check(&self, ports: &Ports, old: &Sample) -> Result<(), String> {
        for (phase, expected, observed) in [
            ("before", &self.before, old.before.as_ref()),
            ("after", &self.expect, Some(&old.after)),
        ] {
            let Some(expected) = expected else { continue };
            let observed = observed.ok_or("E_VECTOR: no before value for this sample")?;
            for (key, s) in ports {
                let want = expected
                    .get(*key)
                    .ok_or_else(|| format!("E_VECTOR: missing output {key}"))?;
                let got = &observed[*key];
                if want
                    .as_ref()
                    .is_some_and(|x| x.bits() > s.ty.width() as u64)
                {
                    return Err(format!(
                        "E_VECTOR: output {key} does not fit {} bits",
                        s.ty.width()
                    ));
                }
                if *want != (!unknown(got, s.ty.width())).then(|| got.value.clone()) {
                    return Err(format!("old: E_MISMATCH: phase={phase} signal={key} expected={} actual={} inputs={}",want.json(),display(got,s.ty.width()),numbers(&self.inputs)));
                }
            }
            if let Some(extra) = expected
                .keys()
                .find(|name| !ports.contains_key(name.as_str()))
            {
                return Err(format!("E_VECTOR: unexpected output {extra}"));
            }
        }
        Ok(())
    }
}

fn outputs(d: &Design) -> Ports<'_> {
    d.signals
        .iter()
        .filter(|s| matches!(s.role, Role::Output { .. }))
        .map(|s| (s.name.as_str(), s))
        .collect()
}

struct Point {
    signal: String,
    width: usize,
    names: [String; 2],
    locations: [Value; 2],
    state: bool,
}

fn points(sides: [&Build; 2], designs: [&Design; 2], rules: &Rules) -> Result<Vec<Point>, String> {
    let ports = sides.map(|b| outputs(&b.root().design));
    let observed = if rules.outputs.is_empty() {
        if ports[0].keys().ne(ports[1].keys()) {
            return Err("E_DIFF: output sets differ; select common pins with --observe".into());
        }
        ports[0].keys().map(|s| s.to_string()).collect()
    } else {
        rules.outputs.clone()
    };
    let taps = designs.map(outputs);
    let mut points = Vec::new();
    for (signals, state) in [(&observed, false), (&rules.state, true)] {
        for signal in signals {
            let names = sides.map(|b| {
                if state {
                    format!("{}.{signal}", b.top)
                } else {
                    signal.clone()
                }
            });
            let resolve = |i: usize| {
                let available = if state { &taps[i] } else { &ports[i] };
                available.get(names[i].as_str()).copied().ok_or_else(|| {
                    format!(
                        "{}: E_DIFF: expected output {}",
                        ["old", "new"][i],
                        names[i]
                    )
                })
            };
            let locations = [resolve(0)?, resolve(1)?];
            if locations[0].ty.width() != locations[1].ty.width() {
                return Err(format!(
                    "E_DIFF: {signal} width {} -> {}",
                    locations[0].ty.width(),
                    locations[1].ty.width()
                ));
            }
            let locations_with_source = std::array::from_fn(|i| {
                let mut d = &sides[i].root().design;
                let mut name = signal.as_str();
                while let Some((part, rest)) = name.split_once('.') {
                    let Some(instance) = d.instances.iter().find(|child| child.name == part) else {
                        break;
                    };
                    d = &sides[i].definitions[&instance.definition].design;
                    name = rest;
                }
                let at = if let Role::Output { drive } = locations[i].role {
                    if state {
                        locations[i].at
                    } else {
                        designs[i].nodes[drive].at
                    }
                } else {
                    locations[i].at
                };
                json!({"path":format!("{}.{signal}",sides[i].top),"source":d.source,"line":at.line,"column":at.column})
            });
            points.push(Point {
                signal: signal.clone(),
                width: locations[0].ty.width(),
                state,
                names,
                locations: locations_with_source,
            });
        }
    }
    if points.is_empty() && rules.transactions.is_empty() {
        return Err("E_DIFF: no outputs, states or transactions to compare".into());
    }
    Ok(points)
}

#[derive(Default)]
struct Raw {
    before: Stats,
    after: Stats,
    state: Stats,
    first: Option<Value>,
}

impl Raw {
    fn compare(
        &mut self,
        points: &[Point],
        index: usize,
        inputs: &Values,
        phase: &str,
        samples: [&ObservedBits; 2],
    ) {
        for p in points {
            let a = &samples[0][&p.names[0]];
            let b = &samples[1][&p.names[1]];
            let stats = if p.state {
                &mut self.state
            } else if phase == "before" {
                &mut self.before
            } else {
                &mut self.after
            };
            let partial = unknown(a, p.width) || unknown(b, p.width);
            stats.record(a != b, partial, || {
                let diff = json!({
                    "kind": if p.state {"state"} else {"output"}, "index": index, "phase": phase,
                    "signal": p.signal, "inputs": numbers(inputs),
                    "old": display(a, p.width), "new": display(b, p.width),
                    "old_source": p.locations[0], "new_source": p.locations[1]
                });
                self.first.get_or_insert_with(|| diff.clone());
                diff
            })
        }
    }
}

pub(super) fn run(
    old: &Build,
    new: &Build,
    rules: &Rules,
    reader: impl BufRead,
) -> Result<Value, String> {
    let plan = |side: &str, b: &Build| {
        let taps = rules
            .state
            .iter()
            .map(|s| format!("{}.{s}", b.top))
            .collect::<Vec<_>>();
        b.probed_simulation_plan(&taps)
            .map_err(|e| diagnostic(side, &b.root().design, e))
    };
    let left = plan("old", old)?;
    let right = plan("new", new)?;
    let designs = [left.design(), right.design()];
    let points = points([old, new], designs, rules)?;
    let mut alignment = Alignment::new(designs, rules)?;
    let ports = outputs(&old.root().design);
    let mut a =
        Engine::new(designs[0], rules.events).map_err(|e| diagnostic("old", designs[0], e))?;
    let mut b =
        Engine::new(designs[1], rules.events).map_err(|e| diagnostic("new", designs[1], e))?;
    let mut raw = Raw::default();
    let mut count = 0usize;
    let mut expected = 0usize;
    let mut step = |index: usize, line: &str| -> Result<(), String> {
        let row = Stimulus::decode(line, rules.events)?;
        let x = a
            .sample(&row.inputs)
            .map_err(|e| diagnostic("old", designs[0], e))?;
        let y = b
            .sample(&row.inputs)
            .map_err(|e| diagnostic("new", designs[1], e))?;
        row.check(&ports, &x)?;
        expected += usize::from(row.expect.is_some() || row.before.is_some());
        let before = match (&x.before, &y.before) {
            (Some(left), Some(right)) => {
                raw.compare(&points, index, &row.inputs, "before", [left, right]);
                Some([left, right])
            }
            (None, None) => None,
            _ => return Err("E_DIFF: only one design has a before phase; use --events".into()),
        };
        let after = [&x.after, &y.after];
        raw.compare(&points, index, &row.inputs, "after", after);
        alignment.sample(index, &row.inputs, before, after)
    };
    let mode = if rules.events { "event" } else { "sample" };
    for line in reader.lines() {
        count += 1;
        let line = line.map_err(|e| format!("{mode} {count}: E_IO: {e}"))?;
        step(count, &line).map_err(|e| format!("{mode} {count}: {e}"))?;
    }
    if count == 0 {
        return Err("E_VECTOR: empty vector stream".into());
    }
    let clock = alignment.clock();
    let (delays, transactions) = alignment.finish();
    let extra = || delays.values().chain(&transactions);
    let first = raw
        .first
        .iter()
        .chain(extra().filter_map(|group| group.get("first_difference").filter(|v| !v.is_null())))
        .min_by_key(|diff| (diff["index"].as_u64(), diff["phase"] == "after"));
    let different = first.is_some()
        || transactions
            .iter()
            .any(|group| group["status"] == "unmatched");
    Ok(json!({
        "mode": if rules.events {"events"} else {"sim"}, "engine": "interpreter", "rows": count,
        "checked_old": expected, "different": different, "first_difference": first,
        "outputs": points.iter().filter(|p| !p.state).map(|p| &p.signal).collect::<Vec<_>>(),
        "probes": rules.state, "before": raw.before.report(), "after": raw.after.report(),
        "state": raw.state.report(), "clock": clock, "delays": delays, "transactions": transactions,
    }))
}
