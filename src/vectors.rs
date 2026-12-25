//! Newline-delimited JSON replay. Read, check and report one observation at a time.
use num_bigint::BigUint;
use serde::de::{self, Deserialize, DeserializeOwned, Deserializer, MapAccess, Visitor};
use serde_json::{json, value::RawValue, Number, Value};
use std::collections::BTreeMap;
use std::fmt;
use std::io::{self, BufRead, Write};
use std::marker::PhantomData;
use std::num::NonZeroUsize;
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

// Only complete observations are buffered. A huge batch size cannot
// preallocate its declared count or retain an entire long-running trace.
const FLUSH_BYTES: usize = 64 * 1024;

pub struct Trace<W> {
    dest: W,
    batch: NonZeroUsize,
    pending: Vec<u8>,
}

impl<W: Write> Trace<W> {
    pub fn new(dest: W, batch: NonZeroUsize) -> Self {
        Self {
            dest,
            batch,
            pending: Vec::new(),
        }
    }

    fn record(&mut self, index: usize, value: &Value) -> io::Result<()> {
        // Interactive replay keeps the original line writer. In particular,
        // a larger second observation must never grow a batch buffer.
        if self.batch == NonZeroUsize::MIN {
            writeln!(self.dest, "{value}")?;
            return self.dest.flush();
        }
        serde_json::to_writer(&mut self.pending, value)?;
        self.pending.push(b'\n');
        if index.is_multiple_of(self.batch.get()) || self.pending.len() >= FLUSH_BYTES {
            self.flush()?;
        }
        Ok(())
    }

    fn flush(&mut self) -> io::Result<()> {
        if !self.pending.is_empty() {
            self.dest.write_all(&self.pending)?;
            self.dest.flush()?;
            self.pending.clear();
        }
        Ok(())
    }
}

fn replay<R: DeserializeOwned>(
    design: &Design,
    reader: impl BufRead,
    out: &mut Trace<impl Write>,
    kind: &str,
    mut step: impl FnMut(usize, R) -> Result<(Value, bool)>,
) -> Result<()> {
    let mut count = 0usize;
    let mut checked = 0usize;
    let io_error = |e| Error::new(design.at, "E_IO", format!("simulation I/O: {e}"));
    let mut observe = |index: usize, line: io::Result<String>| {
        let invalid = |s: String| Error::new(design.at, "E_VECTOR", format!("{kind} {index}: {s}"));
        let line = line.map_err(io_error)?;
        // serde's derived struct decoder also accepts positional tuples.
        if !line.trim_start().starts_with('{') {
            return Err(invalid("expected a JSON object".into()));
        }
        let row = serde_json::from_str(&line).map_err(|e| invalid(e.to_string()))?;
        step(index, row).map_err(|mut e| {
            if e.code != "E_MISMATCH" {
                e.message = format!("{kind} {index}: {}", e.message);
            }
            e
        })
    };
    for line in reader.lines() {
        count += 1;
        let (trace, compared) = observe(count, line).map_err(|mut error| {
            // Deliver the successful prefix before reporting the first bad row.
            if let Err(e) = out.flush() {
                error
                    .message
                    .push_str(&format!(" (E_IO flushing earlier results: {e})"));
            }
            error
        })?;
        checked += usize::from(compared);
        out.record(count, &trace).map_err(io_error)?;
    }
    if count == 0 {
        return Err(Error::new(design.at, "E_VECTOR", "empty vector stream"));
    }
    let end =
        json!({"engine":"interpreter","status":"ok",format!("{kind}s"):count,"checked":checked});
    // Zero closes even a partial batch at EOF.
    out.record(0, &end).map_err(io_error)
}

pub fn run(design: &Design, reader: impl BufRead, out: &mut Trace<impl Write>) -> Result<()> {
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

pub fn events(design: &Design, reader: impl BufRead, out: &mut Trace<impl Write>) -> Result<()> {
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

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Default)]
    struct Sink {
        writes: Vec<Vec<u8>>,
        fail_flush: bool,
    }

    impl Write for Sink {
        fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
            self.writes.push(bytes.to_vec());
            Ok(bytes.len())
        }

        fn flush(&mut self) -> io::Result<()> {
            if self.fail_flush {
                return Err(io::Error::other("sink offline"));
            }
            Ok(())
        }
    }

    #[test]
    fn interactive_output_never_allocates_a_batch() {
        let mut trace = Trace::new(Vec::new(), NonZeroUsize::MIN);
        for (i, value) in [json!(null), json!("y".repeat(256))].iter().enumerate() {
            trace.record(i + 1, value).unwrap();
            assert_eq!(trace.pending.capacity(), 0);
            assert!(trace.dest.ends_with(format!("{value}\n").as_bytes()));
        }
    }

    #[test]
    fn byte_threshold_sends_complete_records_without_moving_the_next_boundary() {
        let mut trace = Trace::new(Sink::default(), NonZeroUsize::new(3).unwrap());
        trace.record(1, &json!(1)).unwrap();
        assert!(trace.dest.writes.is_empty());
        let large = json!("x".repeat(FLUSH_BYTES));
        trace.record(2, &large).unwrap();
        assert_eq!(trace.dest.writes, [format!("1\n{large}\n").as_bytes()]);
        trace.record(3, &json!(3)).unwrap();
        assert_eq!(trace.dest.writes[1], b"3\n");
    }

    #[test]
    fn input_and_output_failures_keep_the_first_error() {
        let design = xdl::compile(
            "T.xdl",
            "module T(in x:bit,out y:bit){drive y=x}",
            &Default::default(),
        )
        .unwrap();
        let good = b"{\"inputs\":{\"x\":1}}\n";
        let mut trace = Trace::new(Sink::default(), NonZeroUsize::MAX);
        let mut input = good.to_vec();
        input.push(0xff);
        let err = run(&design, &input[..], &mut trace).unwrap_err();
        assert_eq!(err.code, "E_IO");
        assert_eq!(
            trace.dest.writes,
            [b"{\"after\":{\"y\":1},\"before\":null,\"sample\":1}\n"]
        );

        for (rows, expected) in [
            (good.as_slice(), "E_IO"),
            (input.as_slice(), "E_IO"),
            (&[good.as_slice(), b"bad"].concat(), "E_VECTOR"),
        ] {
            let sink = Sink {
                fail_flush: true,
                ..Sink::default()
            };
            let mut out = Trace::new(sink, NonZeroUsize::MAX);
            let err = run(&design, rows, &mut out).unwrap_err();
            assert_eq!(err.code, expected);
            assert!(err.message.contains("sink offline"));
            assert_eq!(out.dest.writes.len(), 1);
        }
    }
}
