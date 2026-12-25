//! Newline-delimited JSON replay. Read, check and report one observation at a time.
use num_bigint::BigUint;
use num_traits::ToPrimitive;
use serde::de::{self, Deserialize, DeserializeOwned, Deserializer, MapAccess, Visitor};
use serde::ser::{Serialize, SerializeMap, Serializer};
use serde_json::{json, value::RawValue, Number, Value};
use std::collections::BTreeMap;
use std::fmt;
use std::io::{self, BufRead, Write};
use std::marker::PhantomData;
use std::num::NonZeroUsize;
use xdl::ir::{Design, Role, Signal};
use xdl::sim::{EventInterpreter, Interpreter, Values};
use xdl::{Error, Result};

// Only event expectations can specify an unknown port. Inputs stay two-state.
trait Pin: From<BigUint> + PartialEq {
    const UNKNOWN: Option<Self> = None;
    fn number(&self) -> Option<&BigUint>;
    fn json(&self) -> Value {
        match self.number() {
            None => Value::Null,
            Some(value) => Value::Number(
                value
                    .to_string()
                    .parse::<Number>()
                    .expect("unsigned decimal"),
            ),
        }
    }
}

impl Pin for BigUint {
    fn number(&self) -> Option<&BigUint> {
        Some(self)
    }
}

impl Pin for Option<BigUint> {
    const UNKNOWN: Option<Self> = Some(None);
    fn number(&self) -> Option<&BigUint> {
        self.as_ref()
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

// The declaration index selects the first diagnostic. The wire format
// instead requires stable lexicographic key order. Resolve both once.
struct Outputs<'a> {
    ports: Vec<&'a Signal>,
    sorted: Vec<usize>,
}

impl<'a> Outputs<'a> {
    fn new(ports: impl Iterator<Item = &'a Signal>) -> Self {
        let ports: Vec<_> = ports.collect();
        let mut sorted: Vec<_> = (0..ports.len()).collect();
        sorted.sort_unstable_by_key(|&i| ports[i].name.as_str());
        Self { ports, sorted }
    }

    fn compare<T: Pin>(
        &self,
        design: &Design,
        position: fmt::Arguments,
        inputs: &Values,
        actual: &[T],
        expected: &BTreeMap<String, T>,
    ) -> Result<()> {
        for (s, got) in self.ports.iter().zip(actual) {
            let want = &expected[&s.name];
            if got != want {
                let Role::Output { drive } = s.role else {
                    unreachable!()
                };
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
        Ok(())
    }
}

// Serialize borrowed values directly without an owned per-row object tree.
struct View<'a, T>(&'a Outputs<'a>, &'a [T]);

impl<T: Pin> Serialize for View<'_, T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> std::result::Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.1.len()))?;
        for &slot in &self.0.sorted {
            let name = &self.0.ports[slot].name;
            let pin = &self.1[slot];
            match pin.number().and_then(ToPrimitive::to_u64) {
                Some(n) => map.serialize_entry(name, &n)?,
                None => map.serialize_entry(name, &pin.json())?,
            }
        }
        map.end()
    }
}

#[derive(serde::Serialize)]
struct SampleLine<'a> {
    after: View<'a, BigUint>,
    before: Option<View<'a, BigUint>>,
    sample: usize,
}

#[derive(serde::Serialize)]
struct EventLine<'a> {
    after: View<'a, Option<BigUint>>,
    event: usize,
}

fn encode(line: &mut Vec<u8>, value: &impl Serialize) {
    line.clear();
    serde_json::to_writer(&mut *line, value).expect("JSON observation into memory");
    line.push(b'\n');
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

    fn record(&mut self, index: usize, line: &[u8]) -> io::Result<()> {
        // Interactive requests never wait for a batch or another input.
        if self.batch == NonZeroUsize::MIN {
            self.dest.write_all(line)?;
            return self.dest.flush();
        }
        self.pending.extend_from_slice(line);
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
    mut step: impl FnMut(usize, R, &mut Vec<u8>) -> Result<bool>,
) -> Result<()> {
    let mut count = 0usize;
    let mut checked = 0usize;
    let io_error = |e| Error::new(design.at, "E_IO", format!("simulation I/O: {e}"));
    let mut encoded = Vec::with_capacity(256);
    let mut observe = |index: usize, line: io::Result<String>, target: &mut Vec<u8>| {
        let invalid = |s: String| Error::new(design.at, "E_VECTOR", format!("{kind} {index}: {s}"));
        let line = line.map_err(io_error)?;
        // serde's derived struct decoder also accepts positional tuples.
        if !line.trim_start().starts_with('{') {
            return Err(invalid("expected a JSON object".into()));
        }
        let row = serde_json::from_str(&line).map_err(|e| invalid(e.to_string()))?;
        step(index, row, target).map_err(|mut e| {
            if e.code != "E_MISMATCH" {
                e.message = format!("{kind} {index}: {}", e.message);
            }
            e
        })
    };
    for line in reader.lines() {
        count += 1;
        let compared = observe(count, line, &mut encoded).map_err(|mut error| {
            // Deliver the successful prefix before reporting the first bad row.
            if let Err(e) = out.flush() {
                error
                    .message
                    .push_str(&format!(" (E_IO flushing earlier results: {e})"));
            }
            error
        })?;
        checked += usize::from(compared);
        out.record(count, &encoded).map_err(io_error)?;
    }
    if count == 0 {
        return Err(Error::new(design.at, "E_VECTOR", "empty vector stream"));
    }
    let end =
        json!({"engine":"interpreter","status":"ok",format!("{kind}s"):count,"checked":checked});
    // Zero closes even a partial batch at EOF.
    encode(&mut encoded, &end);
    out.record(0, &encoded).map_err(io_error)
}

pub fn run(design: &Design, reader: impl BufRead, out: &mut Trace<impl Write>) -> Result<()> {
    let mut sim = Interpreter::new(design)?;
    let outputs = Outputs::new(sim.outputs());
    let mut before = vec![BigUint::ZERO; outputs.ports.len()];
    let mut after = before.clone();
    replay(design, reader, out, "sample", |index, row: Row, line| {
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
        let has_before = sim.step_into(inputs, &mut before, &mut after)?;
        if let Some(Pins(expected)) = row.before {
            outputs.compare(
                design,
                format_args!("sample {index} phase=before"),
                inputs,
                &before,
                &expected,
            )?;
        }
        if let Some(Pins(expected)) = &row.expect {
            outputs.compare(
                design,
                format_args!("sample {index} phase=after"),
                inputs,
                &after,
                expected,
            )?;
        }
        encode(
            line,
            &SampleLine {
                after: View(&outputs, &after),
                before: has_before.then_some(View(&outputs, &before)),
                sample: index,
            },
        );
        Ok(row.expect.is_some())
    })
}

pub fn events(design: &Design, reader: impl BufRead, out: &mut Trace<impl Write>) -> Result<()> {
    let mut sim = EventInterpreter::new(design)?;
    let outputs = Outputs::new(sim.outputs());
    replay(design, reader, out, "event", |index, row: Event, line| {
        if let Some(Pins(expected)) = &row.expect {
            sim.validate_expected(expected)?;
        }
        let inputs = &row.inputs.0;
        let after = sim.event_slots(inputs)?;
        if let Some(Pins(expected)) = &row.expect {
            outputs.compare(
                design,
                format_args!("event {index}"),
                inputs,
                after,
                expected,
            )?;
        }
        encode(
            line,
            &EventLine {
                after: View(&outputs, after),
                event: index,
            },
        );
        Ok(row.expect.is_some())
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
            let mut line = Vec::new();
            encode(&mut line, value);
            trace.record(i + 1, &line).unwrap();
            assert_eq!(trace.pending.capacity(), 0);
            assert!(trace.dest.ends_with(format!("{value}\n").as_bytes()));
        }
    }

    #[test]
    fn byte_threshold_sends_complete_records_without_moving_the_next_boundary() {
        let mut trace = Trace::new(Sink::default(), NonZeroUsize::new(3).unwrap());
        trace.record(1, b"1\n").unwrap();
        assert!(trace.dest.writes.is_empty());
        let large = json!("x".repeat(FLUSH_BYTES));
        trace.record(2, format!("{large}\n").as_bytes()).unwrap();
        assert_eq!(trace.dest.writes, [format!("1\n{large}\n").as_bytes()]);
        trace.record(3, b"3\n").unwrap();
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
