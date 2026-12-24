//! Newline-delimited JSON replay. Read, check and report one observation at a time.
use num_bigint::BigUint;
use serde::de::{self, Deserialize, DeserializeOwned, Deserializer, MapAccess, Visitor};
use serde_json::{json, value::RawValue, Number, Value};
use std::collections::BTreeMap;
use std::fmt;
use std::io::{BufRead, Write};
use std::marker::PhantomData;
use xdl::ir::{Design, Role};
use xdl::sim::{EventInterpreter, Interpreter, Values};
use xdl::{Error, Result};

// Only event expectations can specify an unknown port. Inputs stay two-state.
trait Pin: From<BigUint> + PartialEq {
    const UNKNOWN: Option<Self> = None;
    fn json(&self) -> Value;
}

impl Pin for BigUint {
    fn json(&self) -> Value {
        Value::Number(
            self.to_string()
                .parse::<Number>()
                .expect("unsigned decimal"),
        )
    }
}

impl Pin for Option<BigUint> {
    const UNKNOWN: Option<Self> = Some(None);
    fn json(&self) -> Value {
        self.as_ref().map_or(Value::Null, Pin::json)
    }
}

struct Pins<T = BigUint>(BTreeMap<String, T>);

// Reading into a generic JSON map would silently discard duplicate keys.
// Raw numbers keep their full decimal precision and reject booleans and floats.
impl<'de, T: Pin> Deserialize<'de> for Pins<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        struct Ports<T>(PhantomData<T>);
        impl<'de, T: Pin> Visitor<'de> for Ports<T> {
            type Value = Pins<T>;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("a map of port names to values")
            }
            fn visit_map<A: MapAccess<'de>>(
                self,
                mut map: A,
            ) -> std::result::Result<Pins<T>, A::Error> {
                let mut values = BTreeMap::new();
                while let Some(name) = map.next_key::<String>()? {
                    let raw = map.next_value::<&RawValue>()?.get();
                    let value = if raw.bytes().all(|c| c.is_ascii_digit()) {
                        T::from(raw.parse::<BigUint>().map_err(de::Error::custom)?)
                    } else if let ("null", Some(unknown)) = (raw, T::UNKNOWN) {
                        unknown
                    } else {
                        return Err(de::Error::custom(format!(
                            "expected unsigned integer for {name}, got {raw}"
                        )));
                    };
                    if values.insert(name.clone(), value).is_some() {
                        return Err(de::Error::custom(format!("duplicate port {name}")));
                    }
                }
                Ok(Pins(values))
            }
        }
        deserializer.deserialize_map(Ports(PhantomData))
    }
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Row {
    inputs: Pins,
    #[serde(default, deserialize_with = "present")]
    before: Option<Pins>,
    #[serde(default, deserialize_with = "present")]
    expect: Option<Pins>,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Event {
    inputs: Pins,
    #[serde(default, deserialize_with = "present")]
    expect: Option<Pins<Option<BigUint>>>,
}

// An omitted expectation is distinct from explicitly supplying a null map.
fn present<'de, T: Pin, D: Deserializer<'de>>(
    d: D,
) -> std::result::Result<Option<Pins<T>>, D::Error> {
    Pins::deserialize(d).map(Some)
}

fn numbers<T: Pin>(pins: &BTreeMap<String, T>) -> Value {
    Value::Object(
        pins.iter()
            .map(|(name, value)| (name.clone(), value.json()))
            .collect(),
    )
}

fn compare<T: Pin>(
    design: &Design,
    position: fmt::Arguments,
    inputs: &Values,
    actual: &BTreeMap<String, T>,
    expected: &BTreeMap<String, T>,
) -> Result<()> {
    for s in &design.signals {
        if let Role::Output { drive } = s.role {
            let (want, got) = (&expected[&s.name], &actual[&s.name]);
            if got != want {
                let message = format!(
                    "{position} signal={} expected={} actual={} inputs={} in {} {:?}",
                    s.name,
                    want.json(),
                    got.json(),
                    numbers(inputs),
                    design.module,
                    design.parameters
                );
                return Err(Error::new(design.nodes[drive].at, "E_MISMATCH", message));
            }
        }
    }
    Ok(())
}

fn replay<R: DeserializeOwned>(
    design: &Design,
    reader: impl BufRead,
    out: &mut impl Write,
    kind: &str,
    mut step: impl FnMut(usize, R) -> Result<(Value, bool)>,
) -> Result<()> {
    let mut count = 0usize;
    let mut checked = 0usize;
    let io_error = |e| Error::new(design.at, "E_IO", format!("simulation I/O: {e}"));
    for line in reader.lines() {
        count += 1;
        let invalid = |s: String| Error::new(design.at, "E_VECTOR", format!("{kind} {count}: {s}"));
        let line = line.map_err(io_error)?;
        // serde's derived struct decoder also accepts positional tuples.
        if !line.trim_start().starts_with('{') {
            return Err(invalid("expected a JSON object".into()));
        }
        let row = serde_json::from_str(&line).map_err(|e| invalid(e.to_string()))?;
        let (trace, compared) = step(count, row).map_err(|mut e| {
            if e.code != "E_MISMATCH" {
                e.message = format!("{kind} {count}: {}", e.message);
            }
            e
        })?;
        checked += usize::from(compared);
        writeln!(out, "{trace}").map_err(io_error)?;
    }
    if count == 0 {
        return Err(Error::new(design.at, "E_VECTOR", "empty vector stream"));
    }
    let end =
        json!({"engine":"interpreter","status":"ok",format!("{kind}s"):count,"checked":checked});
    writeln!(out, "{end}").map_err(io_error)
}

pub fn run(design: &Design, reader: impl BufRead, out: &mut impl Write) -> Result<()> {
    let mut sim = Interpreter::new(design)?;
    replay(design, reader, out, "sample", |index, row: Row| {
        if row.before.is_some() && (index == 1 || design.domains.is_empty()) {
            return Err(Error::new(
                design.at,
                "E_VECTOR",
                "no before value for this sample",
            ));
        }
        for Pins(expected) in row.before.iter().chain(&row.expect) {
            sim.validate(expected, true)?;
        }
        let inputs = &row.inputs.0;
        let sample = sim.step(inputs)?;
        if let Some(Pins(expected)) = row.before {
            compare(
                design,
                format_args!("sample {index} phase=before"),
                inputs,
                sample.before.as_ref().unwrap(),
                &expected,
            )?;
        }
        if let Some(Pins(expected)) = &row.expect {
            compare(
                design,
                format_args!("sample {index} phase=after"),
                inputs,
                &sample.after,
                expected,
            )?;
        }
        let trace = json!({"sample":index,"before":sample.before.as_ref().map(numbers),"after":numbers(&sample.after)});
        Ok((trace, row.expect.is_some()))
    })
}

pub fn events(design: &Design, reader: impl BufRead, out: &mut impl Write) -> Result<()> {
    let mut sim = EventInterpreter::new(design)?;
    replay(design, reader, out, "event", |index, row: Event| {
        if let Some(Pins(expected)) = &row.expect {
            sim.validate_expected(expected)?;
        }
        let inputs = &row.inputs.0;
        let after = sim.event(inputs)?;
        if let Some(Pins(expected)) = &row.expect {
            compare(
                design,
                format_args!("event {index}"),
                inputs,
                &after,
                expected,
            )?;
        }
        Ok((
            json!({"event":index,"after":numbers(&after)}),
            row.expect.is_some(),
        ))
    })
}
