//! Two-state input generation and scoring of fresh interpreter observations.
use super::formal::{values, Interface};
use num_bigint::BigUint;
use num_traits::Zero;
use serde::de::{self, MapAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{json, value::RawValue, Value};
use std::{collections::BTreeMap, fmt, marker::PhantomData};
use xumi::project::Build;
use xumi::sim::{Sample, Values};

pub(super) const HELP: &str = "xumi verify stimulus SOURCE --seed U64 --count N
xumi verify score SOURCE --trials FILE
Both use the design's implicit-edge inputs; score runs the interpreter.";

// MT19937 with integer-array seeding, for replay of the existing Python trials.
// A 64-bit seed contributes its low word first; leading zero words are omitted.
struct Generator {
    words: [u32; 624],
    index: usize,
}

impl Generator {
    fn new(seed: u64) -> Self {
        let mut words = [0u32; 624];
        words[0] = 19650218;
        let mix = |v: u32, a| (v ^ (v >> 30)).wrapping_mul(a);
        for i in 1..624 {
            words[i] = mix(words[i - 1], 1812433253).wrapping_add(i as u32);
        }
        let key = [seed as u32, (seed >> 32) as u32];
        let mut i = 1;
        for k in 0..(624 + 623) {
            let prev = words[i - 1];
            words[i] = if k < 624 {
                let j = if key[1] == 0 { 0 } else { k % 2 };
                (words[i] ^ mix(prev, 1664525))
                    .wrapping_add(key[j])
                    .wrapping_add(j as u32)
            } else {
                (words[i] ^ mix(prev, 1566083941)).wrapping_sub(i as u32)
            };
            i += 1;
            if i == 624 {
                words[0] = words[623];
                i = 1;
            }
        }
        words[0] = 0x8000_0000;
        Self { words, index: 0 }
    }

    fn word(&mut self) -> u32 {
        let i = self.index;
        self.index = (i + 1) % 624;
        let pair = (self.words[i] & 0x8000_0000) | (self.words[self.index] & 0x7fff_ffff);
        let twist = if pair & 1 == 0 { 0 } else { 0x9908_b0df };
        let mut x = self.words[(i + 397) % 624] ^ (pair >> 1) ^ twist;
        self.words[i] = x;
        x ^= x >> 11;
        x ^= (x << 7) & 0x9d2c_5680;
        x ^= (x << 15) & 0xefc6_0000;
        x ^ (x >> 18)
    }

    fn inputs(&mut self, top: &Interface, step: usize) -> Values {
        let mut inputs = Values::new();
        for (pin, &width) in &top.inputs {
            if Some(pin) == top.clock.as_ref() {
                continue;
            }
            let value = if Some(pin) == top.reset.as_ref() {
                // randrange(16) samples five bits and rejects the upper half.
                let mut n = 0;
                if step > 1 {
                    n = self.word() >> 27;
                    while n >= 16 {
                        n = self.word() >> 27;
                    }
                }
                BigUint::from(n == 0)
            } else {
                // getrandbits consumes low words first and uses the high bits
                // of the last word for a partial limb.
                let words = (0..width)
                    .step_by(32)
                    .map(|offset| self.word() >> 32usize.saturating_sub(width - offset))
                    .collect();
                BigUint::new(words)
            };
            inputs.insert(pin.clone(), value);
        }
        inputs
    }
}

// Never let a repeated key replace an earlier pin, bin or monitor condition.
pub(super) struct Table<T>(pub(super) BTreeMap<String, T>);

impl<'de, T: Deserialize<'de>> Deserialize<'de> for Table<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Entries<T>(PhantomData<T>);
        impl<'de, T: Deserialize<'de>> Visitor<'de> for Entries<T> {
            type Value = Table<T>;

            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("a map of unique names")
            }

            fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Self::Value, M::Error> {
                let mut entries = BTreeMap::new();
                while let Some((name, value)) = map.next_entry::<String, T>()? {
                    if entries.contains_key(&name) || name.is_empty() {
                        return Err(de::Error::custom(format!(
                            "duplicate or empty name {name:?}"
                        )));
                    }
                    entries.insert(name, value);
                }
                Ok(Table(entries))
            }
        }
        deserializer.deserialize_map(Entries(PhantomData))
    }
}

pub(super) type Fields = Table<Box<RawValue>>;

fn number(pin: &str, raw: &RawValue) -> Result<BigUint, String> {
    raw.get()
        .parse()
        .map_err(|_| format!("expected an unsigned integer for {pin}, got {}", raw.get()))
}

pub(super) fn pins(fields: Fields) -> Result<Values, String> {
    fields
        .0
        .into_iter()
        .map(|(name, raw)| number(&name, &raw).map(|n| (name, n)))
        .collect()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Trials {
    seed: Option<u64>,
    frames: Vec<Frame>,
    monitor: Monitor,
    coverage: Table<Fields>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Frame {
    inputs: Option<Fields>,
    before: Option<Fields>,
    after: Fields,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Monitor {
    when: Fields,
    check: Fields,
}

struct Observed {
    inputs: Values,
    sample: Sample,
}

struct Pin {
    previous: bool,
    phase: String,
    name: String,
    width: usize,
}

impl Pin {
    fn bind(path: &str, top: &Interface, monitor: bool) -> Result<Self, String> {
        let prior = path.strip_prefix("previous.");
        let (phase, name) = prior.unwrap_or(path).split_once('.').unwrap_or_default();
        let width = match phase {
            "inputs" if Some(name) != top.clock.as_deref() => top.inputs.get(name),
            "before" if top.clock.is_some() => top.outputs.get(name),
            "after" if !monitor || prior.is_some() || top.clock.is_none() => top.outputs.get(name),
            _ => None,
        }
        .ok_or_else(|| format!("unknown or unavailable pin {path:?}"))?;
        Ok(Self {
            previous: prior.is_some(),
            phase: phase.into(),
            name: name.into(),
            width: *width,
        })
    }

    fn value<'a>(&self, now: &'a Observed, previous: Option<&'a Observed>) -> Option<&'a BigUint> {
        let row = if self.previous { previous? } else { now };
        let values = match self.phase.as_str() {
            "inputs" => &row.inputs,
            "before" => row.sample.before.as_ref()?,
            _ => &row.sample.after,
        };
        Some(&values[&self.name])
    }
}

enum Operand {
    Constant(BigUint),
    Pin(Pin),
    Expected,
}

impl Operand {
    fn value<'a>(
        &'a self,
        now: &'a Observed,
        previous: Option<&'a Observed>,
        expected: Option<&'a BigUint>,
    ) -> Option<&'a BigUint> {
        match self {
            Self::Constant(n) => Some(n),
            Self::Pin(pin) => pin.value(now, previous),
            Self::Expected => expected,
        }
    }
}

enum Mask {
    Include(Operand),
    Exclude(Operand),
}

struct Test {
    lhs: Pin,
    rhs: Operand,
    unequal: bool,
    masks: Vec<Mask>,
}

enum Use {
    Coverage,
    Trigger,
    Assertion,
}

type Predicate = Vec<Test>;

// All tests are conjoined. Monitor consequents always compare a real
// current output at the SAT observation phase, never a stored success flag.
fn bind(fields: Fields, top: &Interface, kind: Use) -> Result<Predicate, String> {
    let monitor = !matches!(kind, Use::Coverage);
    let check = matches!(kind, Use::Assertion);
    if fields.0.is_empty() && !matches!(kind, Use::Trigger) {
        return Err("empty assertion or coverage condition".into());
    }
    let mut terms = vec![];
    for (mut path, raw) in fields.0 {
        if check {
            let phase = if top.clock.is_some() {
                "before"
            } else {
                "after"
            };
            path = format!("{phase}.{path}");
        }
        let lhs = Pin::bind(&path, top, monitor)?;
        let operand = |raw: &RawValue, allow_expected: bool| {
            if let Ok(name) = serde_json::from_str::<String>(raw.get()) {
                if allow_expected && name == "expected" {
                    return Ok(Operand::Expected);
                }
                let pin = Pin::bind(&name, top, monitor)?;
                if pin.width != lhs.width {
                    return Err(format!("width mismatch between {path} and {name}"));
                }
                Ok(Operand::Pin(pin))
            } else {
                let n = number(&path, raw)?;
                if n.bits() > lhs.width as u64 {
                    return Err(format!("{n} does not fit {} bits for {path}", lhs.width));
                }
                Ok(Operand::Constant(n))
            }
        };
        let mut masks = vec![];
        let (right, unequal) = if raw.get().starts_with('{') {
            let Table(mut options) =
                serde_json::from_str::<Fields>(raw.get()).map_err(|e| format!("{path}: {e}"))?;
            let comparison = match (options.remove("eq"), options.remove("ne")) {
                (Some(value), None) => (value, false),
                (None, Some(value)) => (value, true),
                _ => return Err(format!("{path}: expected exactly one of eq or ne")),
            };
            for (key, source) in options {
                let mode = match key.as_str() {
                    "mask" => Mask::Include,
                    "exclude" => Mask::Exclude,
                    _ => return Err(format!("{path}: unexpected comparison key {key:?}")),
                };
                let parts: Vec<&RawValue> = if source.get().starts_with('[') {
                    serde_json::from_str(source.get()).map_err(|e| format!("{path}: {e}"))?
                } else {
                    vec![&source]
                };
                if parts.is_empty() {
                    return Err(format!("{path}: empty {key}"));
                }
                for part in parts {
                    masks.push(mode(operand(part, false)?));
                }
            }
            comparison
        } else {
            (raw, false)
        };
        let rhs = operand(&right, check)?;
        terms.push(Test {
            lhs,
            rhs,
            unequal,
            masks,
        });
    }
    Ok(terms)
}

fn evaluate(
    terms: &Predicate,
    now: &Observed,
    previous: Option<&Observed>,
    expected: Option<&Values>,
) -> Option<bool> {
    for test in terms {
        let actual = test.lhs.value(now, previous)?;
        let want = test
            .rhs
            .value(now, previous, expected.map(|v| &v[&test.lhs.name]))?;
        let unequal = if test.masks.is_empty() {
            actual != want
        } else {
            // Work on the differing bits. Excluding a set removes its intersection
            // without constructing a width-dependent complement of a BigUint.
            let mut diff = actual ^ want;
            for mask in &test.masks {
                match mask {
                    Mask::Include(m) => diff &= m.value(now, previous, None)?,
                    Mask::Exclude(m) => diff ^= &diff & m.value(now, previous, None)?,
                }
            }
            !diff.is_zero()
        };
        if unequal != test.unequal {
            return Some(false);
        }
    }
    Some(true)
}

#[derive(Default, Serialize)]
struct Bin {
    hits: usize,
    first: Option<usize>,
}

#[derive(Default, Serialize)]
struct Counts {
    before: usize,
    after: usize,
    activation: usize,
    assertion_failures: usize,
}

fn score(build: &Build, top: &Interface, file: Trials) -> Result<Value, String> {
    if file.frames.is_empty() || file.coverage.0.is_empty() {
        return Err("expected nonempty frames and coverage".into());
    }
    let mut rng = file.seed.map(Generator::new);
    let count = file.frames.len();
    let when = bind(file.monitor.when, top, Use::Trigger)?;
    let check = bind(file.monitor.check, top, Use::Assertion)?;
    let mut coverage = BTreeMap::new();
    let mut bins = Vec::new();
    for (name, fields) in file.coverage.0 {
        bins.push((name, bind(fields, top, Use::Coverage)?));
    }
    let phase = if top.clock.is_some() {
        "before"
    } else {
        "after"
    };
    let mut sim = build
        .simulation_plan()
        .and_then(|plan| plan.interpreter())
        .map_err(|e| format!("{}: {}", e.code, e.message))?;
    let mut first = serde_json::Map::new();
    let mut counts = Counts::default();
    let mut previous = None;
    for (i, row) in file.frames.into_iter().enumerate() {
        let step = i + 1;
        let inputs = match (rng.as_mut(), row.inputs) {
            (Some(generator), None) => generator.inputs(top, step),
            (None, Some(map)) => pins(map)?,
            _ => {
                return Err(format!(
                    "step {step}: supply either seed or explicit inputs"
                ))
            }
        };
        let error = |e: xumi::Error| format!("step {step}: {}: {}", e.code, e.message);
        let sample = sim.step(&inputs).map_err(error)?;
        let now = Observed { inputs, sample };
        let before = row.before.map(pins).transpose()?;
        let after = pins(row.after)?;
        for (point, actual, gold) in [
            ("before", now.sample.before.as_ref(), before.as_ref()),
            ("after", Some(&now.sample.after), Some(&after)),
        ] {
            let (actual, gold) = match (actual, gold) {
                (None, None) => continue,
                (Some(a), Some(e)) => (a, e),
                _ => return Err(format!("step {step}: invalid {point} observation")),
            };
            sim.validate(gold, true).map_err(error)?;
            if point == "before" {
                counts.before += 1;
            } else {
                counts.after += 1;
            }
            if actual != gold {
                let difference = || {
                    let signal = actual.keys().find(|pin| actual[*pin] != gold[*pin]);
                    json!({
                        "step":step, "phase":point, "signal":signal, "inputs":values(&now.inputs),
                        "actual":values(actual), "expected":values(gold)
                    })
                };
                first.entry("difference").or_insert_with(difference);
                if point == phase {
                    first.entry("equivalence").or_insert_with(difference);
                }
            }
            if point == phase && evaluate(&when, &now, previous.as_ref(), None) == Some(true) {
                counts.activation += 1;
                first
                    .entry("activation")
                    .or_insert_with(|| json!({"step":step}));
                let ok =
                    evaluate(&check, &now, previous.as_ref(), Some(gold)).ok_or_else(|| {
                        format!("E_UNKNOWN: step {step}: unavailable monitor history")
                    })?;
                if !ok {
                    counts.assertion_failures += 1;
                    first.entry("assertion").or_insert_with(|| json!({
                        "step":step, "phase":point, "inputs":values(&now.inputs), "actual":values(actual)
                    }));
                }
            }
        }
        for (name, terms) in &bins {
            let bin = coverage.entry(name).or_insert_with(Bin::default);
            if evaluate(terms, &now, previous.as_ref(), None) == Some(true) {
                bin.hits += 1;
                bin.first.get_or_insert(step);
            }
        }
        previous = Some(now);
    }
    let missing: Vec<_> = coverage
        .iter()
        .filter(|(_, bin)| bin.hits == 0)
        .map(|(name, _)| *name)
        .collect();
    let status = if first.contains_key("difference") || counts.assertion_failures > 0 {
        "failed"
    } else if !missing.is_empty() || counts.activation == 0 {
        "uncovered"
    } else {
        "sampled"
    };
    Ok(json!({
        "status":status, "module":top.name, "samples":count, "engine":"interpreter",
        "counts":counts, "first":first, "coverage":coverage, "missing":missing
    }))
}

pub(super) fn run(
    action: &str,
    build: &Build,
    top: &Interface,
    args: Vec<String>,
) -> Result<Value, String> {
    let mut seed = None;
    let mut count = None;
    let mut trials = None;
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        let value = args
            .next()
            .ok_or_else(|| format!("E_VERIFY: missing value after {arg}"))?;
        match (action, arg.as_str()) {
            ("stimulus", "--seed") if seed.is_none() => {
                seed = Some(
                    value
                        .parse::<u64>()
                        .map_err(|_| "E_VERIFY: expected u64 seed")?,
                )
            }
            ("stimulus", "--count") if count.is_none() => {
                count = Some(
                    value
                        .parse::<usize>()
                        .map_err(|_| "E_VERIFY: expected positive count")?,
                )
            }
            ("score", "--trials") if trials.is_none() => trials = Some(value),
            _ => return Err(format!("E_VERIFY: unexpected or repeated {arg}")),
        }
    }
    if action == "stimulus" {
        let seed = seed.ok_or("E_VERIFY: missing --seed")?;
        let count = count
            .filter(|&n| n > 0)
            .ok_or("E_VERIFY: expected --count N > 0")?;
        let mut generator = Generator::new(seed);
        let mut inputs = vec![];
        for step in 1..=count {
            inputs.push(values(&generator.inputs(top, step)));
        }
        let mut report =
            json!({"status":"generated","module":top.name,"seed":seed,"samples":count});
        report["inputs"] = Value::Array(inputs);
        return Ok(report);
    }
    let path = trials.ok_or("E_VERIFY: missing --trials")?;
    let text = crate::read_source(&path)?;
    let file = serde_json::from_str(&text).map_err(|e| format!("{path}: E_VERIFY: {e}"))?;
    score(build, top, file).map_err(|e| {
        if e.starts_with("E_UNKNOWN:") {
            e
        } else {
            format!("{path}: E_VERIFY: {e}")
        }
    })
}
