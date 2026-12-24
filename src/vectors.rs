//! Newline-delimited JSON replay. Read, check and report one sample at a time.
use serde::de::{self, Deserialize, Deserializer, MapAccess, Visitor};
use serde_json::{json, value::RawValue, Number, Value};
use std::fmt;
use std::io::{BufRead, Write};
use xdl::ir::{Design, Role};
use xdl::sim::{Interpreter, Values};
use xdl::{Error, Result};

struct Pins(Values);

// Reading into a generic JSON map would silently discard duplicate keys.
// Raw numbers keep their full decimal precision and reject booleans and floats.
impl<'de> Deserialize<'de> for Pins {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        struct Ports;
        impl<'de> Visitor<'de> for Ports {
            type Value = Pins;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("a map of port names to nonnegative integers")
            }
            fn visit_map<A: MapAccess<'de>>(
                self,
                mut map: A,
            ) -> std::result::Result<Pins, A::Error> {
                let mut values = Values::new();
                while let Some(name) = map.next_key::<String>()? {
                    let raw = map.next_value::<&RawValue>()?.get();
                    if !raw.bytes().all(|c| c.is_ascii_digit()) {
                        return Err(de::Error::custom(format!(
                            "expected two-state unsigned integer for {name}, got {raw}"
                        )));
                    }
                    let value = raw.parse().map_err(de::Error::custom)?;
                    if values.insert(name.clone(), value).is_some() {
                        return Err(de::Error::custom(format!("duplicate port {name}")));
                    }
                }
                Ok(Pins(values))
            }
        }
        deserializer.deserialize_map(Ports)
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

// An omitted expectation is distinct from explicitly supplying null.
fn present<'de, D: Deserializer<'de>>(d: D) -> std::result::Result<Option<Pins>, D::Error> {
    Pins::deserialize(d).map(Some)
}

fn numbers(pins: &Values) -> Value {
    Value::Object(
        pins.iter()
            .map(|(name, value)| {
                let n = value
                    .to_string()
                    .parse::<Number>()
                    .expect("unsigned decimal");
                (name.clone(), Value::Number(n))
            })
            .collect(),
    )
}

fn compare(
    design: &Design,
    index: usize,
    phase: &str,
    inputs: &Values,
    actual: &Values,
    expected: &Values,
) -> Result<()> {
    for s in &design.signals {
        if let Role::Output { drive } = s.role {
            let (want, got) = (&expected[&s.name], &actual[&s.name]);
            if got != want {
                let input_json = numbers(inputs);
                let signal = &s.name;
                let message = format!(
                    "sample {index} phase={phase} signal={signal} expected={want} actual={got} inputs={input_json} in {} {:?}",
                    design.module, design.parameters
                );
                return Err(Error::new(design.nodes[drive].at, "E_MISMATCH", message));
            }
        }
    }
    Ok(())
}

pub fn run(design: &Design, reader: impl BufRead, out: &mut impl Write) -> Result<()> {
    let mut sim = Interpreter::new(design)?;
    let mut samples = 0usize;
    let mut checked = 0usize;
    let io_error = |e| Error::new(design.at, "E_IO", format!("simulation I/O: {e}"));
    for line in reader.lines() {
        samples += 1;
        let invalid =
            |s: String| Error::new(design.at, "E_VECTOR", format!("sample {samples}: {s}"));
        let context = |mut e: Error| {
            e.message = format!("sample {samples}: {}", e.message);
            e
        };
        let line = line.map_err(io_error)?;
        // serde's derived struct decoder also accepts positional tuples.
        if !line.trim_start().starts_with('{') {
            return Err(invalid("expected a JSON object".into()));
        }
        let row: Row = serde_json::from_str(&line).map_err(|e| invalid(e.to_string()))?;
        if row.before.is_some() && (samples == 1 || design.domains.is_empty()) {
            return Err(invalid("no before value for this sample".into()));
        }
        for Pins(expected) in row.before.iter().chain(&row.expect) {
            sim.validate(expected, true).map_err(context)?;
        }
        let inputs = &row.inputs.0;
        let sample = sim.step(inputs).map_err(context)?;
        if let Some(Pins(expected)) = row.before {
            compare(
                design,
                samples,
                "before",
                inputs,
                sample.before.as_ref().unwrap(),
                &expected,
            )?;
        }
        if let Some(Pins(expected)) = row.expect {
            compare(design, samples, "after", inputs, &sample.after, &expected)?;
            checked += 1;
        }
        let trace = json!({"sample":samples,"before":sample.before.as_ref().map(numbers),"after":numbers(&sample.after)});
        writeln!(out, "{trace}").map_err(io_error)?;
    }
    if samples == 0 {
        return Err(Error::new(design.at, "E_VECTOR", "empty vector stream"));
    }
    let end = json!({"engine":"interpreter","status":"ok","samples":samples,"checked":checked});
    writeln!(out, "{end}").map_err(io_error)
}
