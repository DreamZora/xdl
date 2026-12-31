use num_bigint::BigUint;
use serde::de::{self, Deserializer, MapAccess, Visitor};
use serde_json::{json, value::RawValue, Number, Value};
use std::{collections::BTreeMap, fmt, fs, io::Write, time::Instant};
use xumi::{
    project::{Build, Project},
    sim::{Interpreter, Values},
};

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Case {
    pub(super) sources: Vec<String>,
    #[serde(deserialize_with = "pins")]
    pub(super) params: Values,
    #[serde(default)]
    pub(super) images: BTreeMap<String, String>,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Vector {
    #[serde(deserialize_with = "pins")]
    pub(super) inputs: Values,
    #[serde(default, deserialize_with = "before")]
    pub(super) before: Option<Values>,
    #[serde(deserialize_with = "pins")]
    pub(super) expect: Values,
}

fn before<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Values>, D::Error> {
    pins(d).map(Some)
}

// As in the CLI, use exact decimal input including widths beyond u64.
// Deserializing directly into a map would silently drop duplicate keys.
fn pins<'de, D: Deserializer<'de>>(d: D) -> Result<Values, D::Error> {
    struct Pins;
    impl<'de> Visitor<'de> for Pins {
        type Value = Values;
        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("a map of unsigned values")
        }
        fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Values, M::Error> {
            let mut values = Values::new();
            while let Some((name, raw)) = map.next_entry::<String, &RawValue>()? {
                let text = raw.get();
                if !text.bytes().all(|c| c.is_ascii_digit()) {
                    return Err(de::Error::custom(format!(
                        "invalid unsigned value for {name}"
                    )));
                }
                let value = text.parse().map_err(de::Error::custom)?;
                if values.insert(name.clone(), value).is_some() {
                    return Err(de::Error::custom(format!("duplicate {name}")));
                }
            }
            Ok(values)
        }
    }
    d.deserialize_map(Pins)
}

pub(super) fn decode(text: &str) -> Result<Vec<Vector>, String> {
    let mut rows = Vec::new();
    for (i, line) in text.lines().enumerate() {
        if !line.trim_start().starts_with('{') {
            return Err(format!("sample {} expected JSON object", i + 1));
        }
        rows.push(serde_json::from_str(line).map_err(|e| format!("sample {} {e}", i + 1))?);
    }
    if rows.is_empty() {
        return Err("empty vector stream".into());
    }
    Ok(rows)
}

// Values are stored in declaration order, one after slice followed by
// the optional before slice. Presence comes from the simulator, never
// from the reference rows. A zero-output module still has sample markers.
pub(super) struct Captures {
    pub(super) values: Vec<BigUint>,
    pub(super) has_before: Vec<bool>,
}

impl Captures {
    fn iter(&self, width: usize) -> impl Iterator<Item = (Option<&[BigUint]>, &[BigUint])> {
        let mut slots = self.values.as_slice();
        self.has_before.iter().map(move |&present| {
            let (after, rest) = slots.split_at(width);
            let (before, rest) = rest.split_at(if present { width } else { 0 });
            slots = rest;
            (present.then_some(before), after)
        })
    }
}

pub(super) fn replay(
    sim: &mut Interpreter,
    inputs: &[Vector],
    clocked: bool,
) -> Result<Captures, String> {
    let width = sim.outputs().len();
    // Reserve the complete trace here, inside both the timing and allocation
    // boundaries. The extra slice is scratch space for an absent before.
    let slices = if clocked {
        2 * inputs.len()
    } else {
        inputs.len() + 1
    };
    let mut values = Vec::new();
    values
        .try_reserve_exact(slices.checked_mul(width).ok_or("trace too wide")?)
        .map_err(|e| format!("cannot reserve trace: {e}"))?;
    let mut has_before = Vec::with_capacity(inputs.len());
    for (i, row) in inputs.iter().enumerate() {
        let start = values.len();
        values.resize(start + 2 * width, BigUint::ZERO);
        let (after, before) = values[start..].split_at_mut(width);
        let present = sim
            .step_into(&row.inputs, before, after)
            .map_err(|e| format!("sample {} {e:?}", i + 1))?;
        has_before.push(present);
        if !present {
            values.truncate(start + width);
        }
    }
    Ok(Captures { values, has_before })
}

pub(super) fn check(inputs: &[Vector], names: &[&str], samples: &Captures) -> Result<(), String> {
    if inputs.len() != samples.has_before.len() {
        return Err("sample count mismatch".into());
    }
    for (i, (row, (before, after))) in inputs.iter().zip(samples.iter(names.len())).enumerate() {
        for (phase, expected, actual) in [
            ("before", row.before.as_ref(), before),
            ("after", Some(&row.expect), Some(after)),
        ] {
            let matches = match (expected, actual) {
                (None, None) => true,
                (Some(want), Some(pins)) => {
                    want.len() == names.len()
                        && names
                            .iter()
                            .zip(pins)
                            .all(|(name, v)| want.get(*name) == Some(v))
                }
                _ => false,
            };
            if !matches {
                let observed =
                    actual.map(|pins| names.iter().copied().zip(pins).collect::<BTreeMap<_, _>>());
                return Err(format!(
                    "sample {} {phase} expected={expected:?} actual={observed:?} inputs={:?}",
                    i + 1,
                    row.inputs
                ));
            }
        }
    }
    Ok(())
}

// Keep JSON encoding separate from the measured capture and reference check.
// serde_json orders the object keys independently of output slot order.
fn numbers(names: &[&str], pins: &[BigUint]) -> Value {
    Value::Object(
        names
            .iter()
            .zip(pins)
            .map(|(pin, value)| {
                (
                    (*pin).to_owned(),
                    Value::Number(value.to_string().parse::<Number>().unwrap()),
                )
            })
            .collect(),
    )
}

pub(super) fn encode(engine: &str, names: &[&str], samples: &Captures) -> Vec<u8> {
    let mut out = Vec::new();
    for (i, (before, after)) in samples.iter(names.len()).enumerate() {
        let row = json!({"sample":i+1, "before":before.map(|pins| numbers(names, pins)),
                         "after":numbers(names, after)});
        writeln!(out, "{row}").unwrap();
    }
    let n = samples.has_before.len();
    let end = json!({"engine":engine, "status":"ok","samples":n, "checked":n});
    writeln!(out, "{end}").unwrap();
    out
}

pub(super) fn build_case(case: Case) -> Result<(Build, Instant, Instant), String> {
    let top = case.sources.first().ok_or("missing top file")?;
    let mut sources = BTreeMap::new();
    for path in &case.sources {
        let data = fs::read_to_string(path).map_err(|e| format!("{path} {e}"))?;
        if sources.insert(path.clone(), data).is_some() {
            return Err(format!("duplicate source {path}"));
        }
    }
    let mut images = BTreeMap::new();
    for (key, path) in case.images {
        let text = fs::read_to_string(&path).map_err(|e| format!("{path} {e}"))?;
        images.insert(key, text);
    }
    let mut project = Project::default();
    let start = Instant::now();
    let build = project
        .build_with_images(&sources, top, &case.params, &[], &images)
        .map_err(|e| format!("{e:?}"))?;
    Ok((build, start, Instant::now()))
}
