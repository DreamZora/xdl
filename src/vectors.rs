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
use xumi::ir::{Design, Role, Signal};
use xumi::sim::{EventInterpreter, Interpreter, SimulationPlan, Values};
use xumi::{Error, Result};

// Only event expectations can specify an unknown port. Inputs stay two-state.
pub(crate) trait Pin: From<BigUint> + PartialEq {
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

#[derive(Default)]
pub(crate) struct Pins<T = BigUint>(pub(crate) BTreeMap<String, T>);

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
                        if raw.len() <= 19 {
                            T::from(BigUint::from(
                                raw.parse::<u64>().map_err(de::Error::custom)?,
                            ))
                        } else {
                            T::from(raw.parse::<BigUint>().map_err(de::Error::custom)?)
                        }
                    } else if let ("null", Some(unknown)) = (raw, T::UNKNOWN) {
                        unknown
                    } else {
                        return Err(de::Error::custom(format!(
                            "expected unsigned integer for {name}, got {raw}"
                        )));
                    };
                    use std::collections::btree_map::Entry;
                    match values.entry(name) {
                        Entry::Vacant(slot) => {
                            slot.insert(value);
                        }
                        Entry::Occupied(slot) => {
                            return Err(de::Error::custom(format!(
                                "duplicate port {}",
                                slot.key()
                            )));
                        }
                    }
                }
                Ok(Pins(values))
            }
        }
        deserializer.deserialize_map(Ports(PhantomData))
    }
}

#[derive(Default, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Row {
    pub(crate) inputs: Pins,
    #[serde(default, deserialize_with = "present")]
    pub(crate) before: Option<Pins>,
    #[serde(default, deserialize_with = "present")]
    pub(crate) expect: Option<Pins>,
}

#[derive(Default, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Event {
    pub(crate) inputs: Pins,
    #[serde(default, deserialize_with = "present")]
    pub(crate) expect: Option<Pins<Option<BigUint>>>,
}

// An omitted expectation is distinct from explicitly supplying a null map.
fn present<'de, T: Pin, D: Deserializer<'de>>(
    d: D,
) -> std::result::Result<Option<Pins<T>>, D::Error> {
    Pins::deserialize(d).map(Some)
}

pub(crate) fn numbers<T: Pin>(pins: &BTreeMap<String, T>) -> Value {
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

    fn compare<const STRUCTURED: bool, T: Pin>(
        &self,
        design: &Design,
        index: usize,
        phase: Option<&str>,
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
                let (kind, position) = match phase {
                    Some(p) => ("sample", format!("sample {index} phase={p}")),
                    None => ("event", format!("event {index}")),
                };
                let (expected, actual, inputs) = (want.json(), got.json(), numbers(inputs));
                let message = format!(
                    "{position} signal={} expected={expected} actual={actual} inputs={inputs} in {} {:?}",
                    s.name, design.module, design.parameter_values()
                );
                let mut error = Error::new(design.nodes[drive].at, "E_MISMATCH", message);
                if STRUCTURED {
                    error.context_mut().event = Some(json!({
                        "kind":kind, "index":index, "phase":phase.unwrap_or("after"),
                        "signal":s.name, "expected":expected, "actual":actual, "inputs":inputs
                    }));
                }
                return Err(error);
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

mod receipt;
pub(crate) use receipt::project_trace;

/// Each callback borrows settled slots for one row. Only the wire sink
/// performs I/O, after all checks on this row have succeeded.
trait Observations {
    fn observe(&mut self, row: &impl Serialize);
    fn commit(&mut self, _index: usize) -> io::Result<()> {
        Ok(())
    }
    fn drain(&mut self) -> io::Result<()> {
        Ok(())
    }
}

struct CheckOnly;

impl Observations for CheckOnly {
    fn observe(&mut self, _: &impl Serialize) {}
}

#[derive(Debug)]
pub(crate) struct Counts {
    pub(crate) count: usize,
    // Only rows with an after expectation contribute, as in CLI traces.
    pub(crate) checked: usize,
    pub(crate) ports: usize,
}

// Only complete observations are buffered. A huge batch size cannot
// preallocate its declared count or retain an entire long-running trace.
const FLUSH_BYTES: usize = 64 * 1024;

pub struct Trace<W> {
    dest: W,
    batch: NonZeroUsize,
    pending: Vec<u8>,
}

struct JsonLines<'a, W> {
    trace: &'a mut Trace<W>,
    row: Vec<u8>,
}

impl<W: Write> Observations for JsonLines<'_, W> {
    fn observe(&mut self, row: &impl Serialize) {
        encode(&mut self.row, row);
    }

    fn commit(&mut self, index: usize) -> io::Result<()> {
        self.trace.record(index, &self.row)
    }

    fn drain(&mut self) -> io::Result<()> {
        self.trace.flush()
    }
}

impl<W: Write> Trace<W> {
    pub fn new(dest: W, batch: NonZeroUsize) -> Self {
        Self {
            dest,
            batch,
            pending: Vec::new(),
        }
    }

    fn lines(&mut self) -> JsonLines<'_, W> {
        JsonLines {
            trace: self,
            row: Vec::with_capacity(256),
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

pub fn select_engine(name: Option<&str>, vectors: bool) -> std::result::Result<bool, String> {
    match name {
        None => Ok(false),
        Some(_) if !vectors => Err("engine requires sim or events".into()),
        Some("interpreter") => Ok(false),
        Some("orc") => Ok(true),
        Some(name) => Err(format!(
            "unknown engine {name:?}, expected interpreter or orc"
        )),
    }
}

pub fn has_orc(plan: &SimulationPlan, events: bool) -> bool {
    #[cfg(feature = "llvm-orc")]
    {
        if events {
            plan.has_orc_events()
        } else {
            plan.has_orc()
        }
    }
    #[cfg(not(feature = "llvm-orc"))]
    {
        let _ = (plan, events);
        false
    }
}

#[cfg(feature = "llvm-orc")]
mod jit;

pub fn orc_events(plan: &SimulationPlan) -> Result<EventInterpreter<'_>> {
    #[cfg(feature = "llvm-orc")]
    {
        plan.orc_events()
    }
    #[cfg(not(feature = "llvm-orc"))]
    {
        Err(Error::new(
            plan.design().at,
            "E_TARGET",
            "ORC requires a build with --features llvm-orc",
        ))
    }
}

pub fn orc<const STRUCTURED: bool>(
    plan: &SimulationPlan,
    reader: impl BufRead,
    out: &mut Trace<impl Write>,
    interactive: bool,
) -> Result<()> {
    #[cfg(feature = "llvm-orc")]
    {
        jit::run::<STRUCTURED>(plan, reader, out, interactive, None)
    }
    #[cfg(not(feature = "llvm-orc"))]
    {
        let _ = (reader, out, interactive);
        Err(Error::new(
            plan.design().at,
            "E_TARGET",
            "ORC requires a build with --features llvm-orc",
        ))
    }
}

struct Stream<'a, const STRUCTURED: bool> {
    design: &'a Design,
    kind: &'static str,
}

impl<const STRUCTURED: bool> Stream<'_, STRUCTURED> {
    fn io(&self, e: io::Error) -> Error {
        Error::new(self.design.at, "E_IO", format!("simulation I/O: {e}"))
    }
    fn decode<R: DeserializeOwned>(&self, index: usize, line: io::Result<String>) -> Result<R> {
        self.parse(index, &line.map_err(|e| self.io(e))?)
    }
    fn parse<R: DeserializeOwned>(&self, index: usize, line: &str) -> Result<R> {
        let invalid = |s: String| {
            Error::new(
                self.design.at,
                "E_VECTOR",
                format!("{} {index}: {s}", self.kind),
            )
        };
        if !line.trim_start().starts_with('{') {
            return Err(invalid("expected a JSON object".into()));
        }
        serde_json::from_str(line).map_err(|e| invalid(e.to_string()))
    }

    fn at(&self, index: usize, mut error: Error) -> Error {
        if error.code != "E_MISMATCH" {
            error.message = format!("{} {index}: {}", self.kind, error.message);
        }
        error
    }
    fn context(&self, index: usize, mut error: Error) -> Error {
        if STRUCTURED {
            let context = error.context_mut();
            context
                .instance
                .get_or_insert_with(|| self.design.module.clone());
            context
                .parameters
                .get_or_insert_with(|| self.design.parameter_values());
            context
                .event
                .get_or_insert_with(|| json!({"kind":self.kind,"index":index}));
        }
        error
    }
    fn fail(&self, index: usize, mut error: Error, out: &mut impl Observations) -> Error {
        if let Err(e) = out.drain() {
            error
                .message
                .push_str(&format!(" (E_IO flushing earlier results: {e})"));
        }
        self.context(index, error)
    }
    fn record(&self, index: usize, out: &mut impl Observations) -> Result<()> {
        out.commit(index)
            .map_err(|e| self.context(index, self.io(e)))
    }
    fn finish(
        &self,
        count: usize,
        checked: usize,
        engine: &str,
        out: &mut impl Observations,
    ) -> Result<()> {
        if count == 0 {
            return Err(Error::new(
                self.design.at,
                "E_VECTOR",
                "empty vector stream",
            ));
        }
        // Keep the JSON map's lexical order without allocating its keys or
        // round-tripping the two counts through arbitrary-precision numbers.
        #[derive(serde::Serialize)]
        struct End<'a> {
            checked: usize,
            engine: &'a str,
            #[serde(skip_serializing_if = "Option::is_none")]
            events: Option<usize>,
            #[serde(skip_serializing_if = "Option::is_none")]
            samples: Option<usize>,
            status: &'static str,
        }
        let end = End {
            checked,
            engine,
            events: (self.kind == "event").then_some(count),
            samples: (self.kind == "sample").then_some(count),
            status: "ok",
        };
        out.observe(&end);
        out.commit(0).map_err(|e| self.io(e))
    }
}

fn replay<const STRUCTURED: bool, R: DeserializeOwned, O: Observations>(
    design: &Design,
    reader: impl BufRead,
    out: &mut O,
    kind: &'static str,
    engine: &'static str,
    ports: usize,
    mut step: impl FnMut(usize, R, &mut O) -> Result<bool>,
) -> Result<Counts> {
    let stream = Stream::<STRUCTURED> { design, kind };
    let mut count = 0;
    let mut checked = 0;
    for line in reader.lines() {
        count += 1;
        let compared = stream
            .decode(count, line)
            .and_then(|row| step(count, row, out).map_err(|e| stream.at(count, e)))
            .map_err(|e| stream.fail(count, e, out))?;
        checked += usize::from(compared);
        stream.record(count, out)?;
    }
    stream.finish(count, checked, engine, out)?;
    Ok(Counts {
        count,
        checked,
        ports,
    })
}

/// Start a new replay, sharing only the immutable model. On failure the
/// caller receives the same complete JSONL prefix as the streaming CLI.
#[cfg(test)]
fn planned(plan: &SimulationPlan, events: bool, text: &str, trace: &mut Vec<u8>) -> Result<()> {
    trace.clear();
    planned_to(plan, events, text, trace)
}

/// Full replay keeps validating *all* expected outputs, including those after
/// the first error. Only the comparison moves to the caller in Observe mode.
#[derive(Clone, Copy)]
pub(crate) enum Expectations {
    Check,
    Observe,
}

pub fn planned_to(
    plan: &SimulationPlan,
    events: bool,
    text: &str,
    trace: impl Write,
) -> Result<()> {
    planned_with_expectations(plan, events, text, trace, Expectations::Check)
}

pub(crate) fn planned_with_expectations(
    plan: &SimulationPlan,
    events: bool,
    text: &str,
    trace: impl Write,
    expectations: Expectations,
) -> Result<()> {
    let mut out = Trace::new(trace, NonZeroUsize::MIN);
    planned_into(plan, events, text, &mut out.lines(), expectations).map(drop)
}

/// Count and check the same samples as a full trace, without encoding them.
pub(crate) fn checked(plan: &SimulationPlan, events: bool, text: &str) -> Result<Counts> {
    planned_into(plan, events, text, &mut CheckOnly, Expectations::Check)
}

fn planned_into(
    plan: &SimulationPlan,
    events: bool,
    text: &str,
    out: &mut impl Observations,
    expectations: Expectations,
) -> Result<Counts> {
    if events {
        event_rows::<true>(
            plan.design(),
            plan.event_interpreter()?,
            text.as_bytes(),
            out,
            expectations,
        )
    } else {
        replay_samples::<true>(
            plan.design(),
            plan.interpreter()?,
            text.as_bytes(),
            out,
            expectations,
        )
    }
}

pub fn run(design: &Design, reader: impl BufRead, out: &mut Trace<impl Write>) -> Result<()> {
    replay_samples::<false>(
        design,
        Interpreter::new(design)?,
        reader,
        &mut out.lines(),
        Expectations::Check,
    )
    .map(drop)
}

impl Row {
    pub(crate) fn validate(
        &self,
        design: &Design,
        index: usize,
        validate: impl Fn(&Values) -> Result<()>,
    ) -> Result<()> {
        if self.before.is_some() && (index == 1 || design.domains.is_empty()) {
            return Err(Error::new(
                design.at,
                "E_VECTOR",
                "no before value for this sample",
            ));
        }
        for Pins(expected) in self.before.iter().chain(&self.expect) {
            validate(expected)?;
        }
        Ok(())
    }

    fn report<const STRUCTURED: bool>(
        &self,
        design: &Design,
        index: usize,
        outputs: &Outputs<'_>,
        before: Option<&[BigUint]>,
        after: &[BigUint],
        out: &mut impl Observations,
    ) -> Result<bool> {
        if let Some(Pins(expected)) = &self.before {
            outputs.compare::<STRUCTURED, _>(
                design,
                index,
                Some("before"),
                &self.inputs.0,
                before.expect("validated before phase"),
                expected,
            )?;
        }
        if let Some(Pins(expected)) = &self.expect {
            outputs.compare::<STRUCTURED, _>(
                design,
                index,
                Some("after"),
                &self.inputs.0,
                after,
                expected,
            )?;
        }
        out.observe(&SampleLine {
            after: View(outputs, after),
            before: before.map(|v| View(outputs, v)),
            sample: index,
        });
        Ok(self.expect.is_some())
    }
}

fn replay_samples<const STRUCTURED: bool>(
    design: &Design,
    mut sim: Interpreter<'_>,
    reader: impl BufRead,
    out: &mut impl Observations,
    expectations: Expectations,
) -> Result<Counts> {
    let outputs = Outputs::new(sim.outputs());
    let mut before = vec![BigUint::ZERO; outputs.ports.len()];
    let mut after = before.clone();
    replay::<STRUCTURED, _, _>(
        design,
        reader,
        out,
        "sample",
        "interpreter",
        outputs.ports.len(),
        |index, mut row: Row, sink| {
            row.validate(design, index, |v| sim.validate(v, true))?;
            if matches!(expectations, Expectations::Observe) {
                row.before = None;
                row.expect = None;
            }
            let has_before = sim.step_into(&row.inputs.0, &mut before, &mut after)?;
            row.report::<STRUCTURED>(
                design,
                index,
                &outputs,
                has_before.then_some(&before),
                &after,
                sink,
            )
        },
    )
}

/// Opt-in event observations expose each output's known mask without
/// changing the existing null-or-integer expectation contract.
pub fn events_known(
    design: &Design,
    mut sim: EventInterpreter<'_>,
    reader: impl BufRead,
    out: &mut Trace<impl Write>,
) -> Result<()> {
    let outputs = Outputs::new(sim.outputs());
    replay::<false, _, _>(
        design,
        reader,
        &mut out.lines(),
        "event",
        sim.engine(),
        outputs.ports.len(),
        |index, row: Event, sink| {
            if let Some(Pins(expected)) = &row.expect {
                sim.validate_expected(expected)?;
            }
            let inputs = &row.inputs.0;
            let bits = sim.event_bits(inputs)?;
            if let Some(Pins(expected)) = &row.expect {
                let actual: Vec<_> = outputs
                    .ports
                    .iter()
                    .map(|s| {
                        let b = &bits[&s.name];
                        (b.known.count_ones() == s.ty.width() as u64).then(|| b.value.clone())
                    })
                    .collect();
                outputs.compare::<false, _>(design, index, None, inputs, &actual, expected)?;
            }
            let after: BTreeMap<_, _> = bits
                .into_iter()
                .map(|(name, b)| (name, json!({"value":b.value.json(),"known":b.known.json()})))
                .collect();
            sink.observe(&json!({"event":index, "after":after}));
            Ok(row.expect.is_some())
        },
    )
    .map(drop)
}

pub fn replay_events<const STRUCTURED: bool>(
    design: &Design,
    sim: EventInterpreter<'_>,
    reader: impl BufRead,
    out: &mut Trace<impl Write>,
    expectations: Expectations,
) -> Result<()> {
    event_rows::<STRUCTURED>(design, sim, reader, &mut out.lines(), expectations).map(drop)
}

fn event_rows<const STRUCTURED: bool>(
    design: &Design,
    mut sim: EventInterpreter<'_>,
    reader: impl BufRead,
    out: &mut impl Observations,
    expectations: Expectations,
) -> Result<Counts> {
    let outputs = Outputs::new(sim.outputs());
    replay::<STRUCTURED, _, _>(
        design,
        reader,
        out,
        "event",
        sim.engine(),
        outputs.ports.len(),
        |index, row: Event, sink| {
            row.report::<STRUCTURED>(design, index, &mut sim, &outputs, expectations, sink)
        },
    )
}

impl Event {
    fn report<const STRUCTURED: bool>(
        &self,
        design: &Design,
        index: usize,
        sim: &mut EventInterpreter<'_>,
        outputs: &Outputs<'_>,
        expectations: Expectations,
        out: &mut impl Observations,
    ) -> Result<bool> {
        if let Some(Pins(expected)) = &self.expect {
            sim.validate_expected(expected)?;
        }
        let inputs = &self.inputs.0;
        let after = sim.event_slots(inputs)?;
        let check = matches!(expectations, Expectations::Check);
        if let (true, Some(Pins(expected))) = (check, &self.expect) {
            outputs.compare::<STRUCTURED, _>(design, index, None, inputs, after, expected)?;
        }
        out.observe(&EventLine {
            after: View(outputs, after),
            event: index,
        });
        Ok(check && self.expect.is_some())
    }
}

mod snapshot;
pub(crate) use snapshot::{orc_snapshot, ReplayCache};

pub fn verify(
    build: &xumi::project::Build,
    reader: impl BufRead,
    events: bool,
    orc: bool,
) -> Result<Value> {
    use xumi::verification::Sampling;
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Stimulus {
        inputs: Pins,
    }
    let stream = Stream::<false> {
        design: &build.root().design,
        kind: if events { "event" } else { "sample" },
    };
    let mode = match (events, orc) {
        (true, true) => Sampling::OrcEvents,
        (true, false) => Sampling::Events,
        (false, false) => Sampling::Sim,
        (false, true) => Sampling::Orc,
    };
    let inputs = reader.lines().enumerate().map(|(i, line)| {
        stream
            .decode::<Stimulus>(i + 1, line)
            .map(|row| row.inputs.0)
    });
    build.verify_vectors(mode, inputs)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn build(source: &str) -> xumi::project::Build {
        let files = BTreeMap::from([("top.xum".into(), source.into())]);
        xumi::project::Project::default()
            .build(&files, "top.xum", &Default::default())
            .unwrap()
    }

    #[test]
    fn planned_samples_keep_only_the_prefix_and_first_bad_phase() {
        let project = build(include_str!("../examples/counter/next.xum"));
        let plan = project.simulation_plan().unwrap();
        let inputs = json!({"rst":0,"clear":0,"enable":1});
        let reset = r#"{"inputs":{"rst":1,"clear":0,"enable":0}}"#;
        let mut trace = vec![];
        for (before, phase, actual) in [(3, "before", 0), (0, "after", 1)] {
            let bad = json!({"inputs":inputs,"before":{"value":before},"expect":{"value":3}});
            let text = format!("{reset}\n{bad}\ninvalid");
            let error = planned(plan, false, &text, &mut trace).unwrap_err();
            assert_eq!(error.code, "E_MISMATCH");
            let context = error.context.unwrap();
            assert_eq!(context.instance.as_deref(), Some("Counter"));
            assert_eq!(context.parameters.unwrap()["W"], 4u32.into());
            assert_eq!(
                context.event,
                Some(json!({
                    "kind":"sample", "index":2, "phase":phase, "signal":"value",
                    "inputs":inputs, "expected":3, "actual":actual
                }))
            );
            assert_eq!(
                trace,
                b"{\"after\":{\"value\":0},\"before\":null,\"sample\":1}\n"
            );
        }
        // Using the same plan with no reset must never resume the failed run.
        let text = json!({"inputs":inputs}).to_string();
        let error = planned(plan, false, &text, &mut trace).unwrap_err();
        assert_eq!(error.code, "E_UNINITIALIZED");
        assert_eq!(
            error.context.unwrap().event,
            Some(json!({"kind":"sample","index":1}))
        );
        assert!(trace.is_empty());
    }

    #[test]
    fn planned_events_restart_clock_history_and_track_unknown_ports() {
        let project = build(include_str!("../examples/clocks/phases.xum"));
        let plan = project.simulation_plan().unwrap();
        let start = r#"{"inputs":{"clk":0,"a":1,"b":0},"expect":{"a_q":null,"b_q":null}}"#;
        let rise = r#"{"inputs":{"clk":1,"a":1,"b":0},"expect":{"a_q":1,"b_q":null}}"#;
        let text = format!("{start}\n{rise}");
        let mut cli = Trace::new(Vec::new(), NonZeroUsize::MAX);
        replay_events::<false>(
            plan.design(),
            EventInterpreter::new(plan.design()).unwrap(),
            text.as_bytes(),
            &mut cli,
            Expectations::Check,
        )
        .unwrap();
        let mut trace = vec![];
        planned(plan, true, &text, &mut trace).unwrap();
        assert_eq!(trace, cli.dest);
        let bad = start.replace("\"a_q\":null", "\"a_q\":1");
        let error = planned(plan, true, &bad, &mut trace).unwrap_err();
        assert_eq!(error.code, "E_MISMATCH");
        assert_eq!(
            error.context.unwrap().event,
            Some(json!({
                "kind":"event","index":1,"phase":"after","signal":"a_q",
                "inputs":{"clk":0,"a":1,"b":0},"expected":1,"actual":null
            }))
        );
        assert!(trace.is_empty());
        let malformed = format!("{start}\n{{\"inputs\":{{\"clk\":1,\"clk\":0}}}}");
        let error = planned(plan, true, &malformed, &mut trace).unwrap_err();
        assert_eq!(error.code, "E_VECTOR");
        assert_eq!(
            error.context.unwrap().event,
            Some(json!({"kind":"event","index":2}))
        );
        assert_eq!(
            trace,
            b"{\"after\":{\"a_q\":null,\"b_q\":null},\"event\":1}\n"
        );
        planned(plan, true, &text, &mut trace).unwrap();
        assert_eq!(trace, cli.dest);
    }

    #[test]
    fn structured_mismatch_keeps_wide_decimal_values() {
        let project = build("module Bus(in x:uint[129],out y:uint[129]){drive y=x}");
        let plan = project.simulation_plan().unwrap();
        let value = "340282366920938463463374607431768211456";
        let text = format!(r#"{{"inputs":{{"x":{value}}},"expect":{{"y":0}}}}"#);
        let error = planned(plan, false, &text, &mut vec![]).unwrap_err();
        let event = error.context.unwrap().event.unwrap();
        assert_eq!(event["actual"].to_string(), value);
        assert_eq!(event["inputs"]["x"].to_string(), value);
    }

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
        let design = xumi::compile(
            "T.xum",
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
