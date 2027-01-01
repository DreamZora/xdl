//! Bind every plan operand to the elaborated interface, including drive
//! alternatives which might not fire for this seed.
use super::drive::{Drive, Phase};
use num_bigint::BigUint;
use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};
use xumi::ir::{Design, Role, Type};
use xumi::sim::{Sample, Values};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct File {
    seed: u64,
    phase: Vec<RawPhase>,
    score: Vec<RawScore>,
    #[serde(default)]
    cross: Vec<RawCross>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RawPhase {
    cycles: usize,
    drive: toml::Table,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct RawScore {
    name: String,
    accept: toml::Table,
    deliver: toml::Table,
    cancel: Option<toml::Table>,
    expected: Vec<String>,
    actual: Vec<String>,
    #[serde(default)]
    order: Order,
}

#[derive(Clone, Copy, Default, Deserialize)]
#[serde(rename_all = "lowercase")]
pub(super) enum Order {
    #[default]
    Fifo,
    Any,
    Id,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct RawCross {
    name: String,
    axes: Vec<String>,
    bins: Vec<Vec<toml::Value>>,
    when: Option<toml::Table>,
}

pub(super) struct Plan {
    pub seed: u64,
    pub phases: Vec<Phase>,
    pub rows: Vec<usize>,
    pub scores: Vec<Score>,
    pub crosses: Vec<Cross>,
    pub reset: String,
    pub active_high: bool,
}

pub(super) struct Score {
    pub name: String,
    pub accept: Condition,
    pub deliver: Condition,
    pub cancel: Option<Condition>,
    pub expected: Vec<Pin>,
    pub actual: Vec<Pin>,
    pub order: Order,
}

pub(super) struct Cross {
    pub name: String,
    pub axes: Vec<Pin>,
    pub bins: Vec<Vec<BigUint>>,
    pub when: Option<Condition>,
}

pub(super) struct Observation {
    pub inputs: Values,
    pub sample: Sample,
}

pub(super) struct Ports<'a> {
    pub inputs: BTreeMap<&'a str, usize>,
    pub outputs: BTreeMap<&'a str, usize>,
}

pub(super) struct Pin {
    pub phase: Point,
    pub name: String,
    pub width: usize,
}

pub(super) enum Point {
    Input,
    Before,
    After,
}

impl Pin {
    pub fn bind(ports: &Ports<'_>, path: &str, previous: bool) -> Result<Self, String> {
        let (phase, name) = path.split_once('.').unwrap_or_default();
        let port = match (phase, previous) {
            ("prev", true) if ports.inputs.contains_key(name) => Some(Point::Input),
            ("prev", true) if ports.outputs.contains_key(name) => Some(Point::After),
            ("in", false) if ports.inputs.contains_key(name) => Some(Point::Input),
            ("before", false) if ports.outputs.contains_key(name) => Some(Point::Before),
            ("after", false) if ports.outputs.contains_key(name) => Some(Point::After),
            _ => None,
        };
        let phase = port.ok_or_else(|| format!("unknown or unavailable pin {path:?}"))?;
        let width = match phase {
            Point::Input => ports.inputs[name],
            _ => ports.outputs[name],
        };
        Ok(Self {
            phase,
            name: name.to_owned(),
            width,
        })
    }

    pub fn path(&self) -> String {
        let phase = match self.phase {
            Point::Input => "in",
            Point::Before => "before",
            Point::After => "after",
        };
        format!("{phase}.{}", self.name)
    }
}

// The cycles engine never yields unknown outputs. Event monitors may
// encounter them; only an actual read of an unresolved pin is an error.
pub(super) trait Read {
    fn value(&self, pin: &Pin) -> Result<&BigUint, String>;
}

impl Read for Observation {
    fn value(&self, pin: &Pin) -> Result<&BigUint, String> {
        let map = match pin.phase {
            Point::Input => &self.inputs,
            Point::Before => self.sample.before.as_ref().expect("clocked observation"),
            Point::After => &self.sample.after,
        };
        Ok(&map[&pin.name])
    }
}

pub(super) fn literal(raw: &toml::Value, width: usize) -> Result<BigUint, String> {
    let value = match raw {
        toml::Value::Integer(i) => u64::try_from(*i).ok().map(BigUint::from),
        toml::Value::String(s) => s.parse::<BigUint>().ok(),
        _ => None,
    }
    .ok_or_else(|| format!("expected unsigned integer, got {raw:?}"))?;
    if value.bits() > width as u64 {
        return Err(format!("{value} does not fit {width} bits"));
    }
    Ok(value)
}

pub(super) struct Condition(pub Vec<(Pin, BigUint)>);

impl Condition {
    pub fn bind(ports: &Ports<'_>, table: &toml::Table, previous: bool) -> Result<Self, String> {
        if table.is_empty() {
            return Err("empty condition".into());
        }
        let mut tests = vec![];
        for (path, raw) in table {
            let pin = Pin::bind(ports, path, previous)?;
            let value = literal(raw, pin.width).map_err(|m| format!("{path}: {m}"))?;
            tests.push((pin, value));
        }
        Ok(Self(tests))
    }

    pub fn matches(&self, row: &impl Read) -> Result<bool, String> {
        let mut unknown = None;
        for (pin, value) in &self.0 {
            match row.value(pin) {
                Ok(actual) if actual != value => return Ok(false),
                Ok(_) => (),
                Err(name) => unknown = Some(name),
            }
        }
        unknown.map_or(Ok(true), Err)
    }
}

fn pins(ports: &Ports<'_>, paths: &[String]) -> Result<Vec<Pin>, String> {
    paths
        .iter()
        .map(|path| Pin::bind(ports, path, false))
        .collect()
}

impl RawScore {
    pub fn bind(&self, ports: &Ports<'_>) -> Result<Score, String> {
        let expected = pins(ports, &self.expected)?;
        let actual = pins(ports, &self.actual)?;
        if expected.is_empty() || expected.len() != actual.len() {
            return Err("expected and actual need the same nonzero arity".into());
        }
        for (i, (a, b)) in expected.iter().zip(&actual).enumerate() {
            if a.width != b.width {
                return Err(format!(
                    "{} is {} bits but {} is {} bits",
                    self.expected[i], a.width, self.actual[i], b.width
                ));
            }
        }
        Ok(Score {
            name: self.name.clone(),
            accept: Condition::bind(ports, &self.accept, false)?,
            deliver: Condition::bind(ports, &self.deliver, false)?,
            cancel: self
                .cancel
                .as_ref()
                .map(|table| Condition::bind(ports, table, false))
                .transpose()?,
            expected,
            actual,
            order: self.order,
        })
    }
}

impl RawCross {
    pub fn bind(&self, ports: &Ports<'_>) -> Result<Cross, String> {
        if self.axes.len() < 2
            || self.axes.iter().collect::<BTreeSet<_>>().len() != self.axes.len()
            || self.bins.is_empty()
        {
            return Err("expected at least two distinct axes and nonempty bins".into());
        }
        let axes = pins(ports, &self.axes)?;
        let mut bins = Vec::new();
        for raw in &self.bins {
            if raw.len() != axes.len() {
                return Err("each bin needs one value per axis".into());
            }
            bins.push(
                raw.iter()
                    .zip(&axes)
                    .map(|(x, a)| literal(x, a.width))
                    .collect::<Result<Vec<_>, _>>()?,
            );
        }
        if bins.iter().collect::<BTreeSet<_>>().len() != bins.len() {
            return Err("duplicate cross bin".into());
        }
        Ok(Cross {
            name: self.name.clone(),
            axes,
            bins,
            when: self
                .when
                .as_ref()
                .map(|table| Condition::bind(ports, table, false))
                .transpose()?,
        })
    }
}

impl<'a> Ports<'a> {
    pub fn new(design: &'a Design) -> Self {
        let mut ports = Ports {
            inputs: BTreeMap::new(),
            outputs: BTreeMap::new(),
        };
        for pin in &design.signals {
            match pin.role {
                Role::Input if pin.ty != Type::Clock => {
                    ports.inputs.insert(&pin.name, pin.ty.width())
                }
                Role::Output { .. } => ports.outputs.insert(&pin.name, pin.ty.width()),
                _ => None,
            };
        }
        ports
    }
}

impl Plan {
    pub fn bind(text: &str, design: &Design) -> Result<Self, String> {
        let file: File = toml::from_str(text).map_err(|e| e.to_string())?;
        let mut domains = design.domains.values();
        let domain = domains
            .next()
            .filter(|_| domains.next().is_none())
            .ok_or("bench needs one clock domain")?;
        let reset = domain.reset.clone().ok_or("bench requires a reset pin")?;
        let ports = Ports::new(design);
        if file.phase.is_empty() || file.score.is_empty() {
            return Err("expected phases and scoreboards".into());
        }
        let mut rows = Vec::new();
        let mut phases = Vec::new();
        for (i, phase) in file.phase.into_iter().enumerate() {
            if phase.cycles == 0 || phase.cycles > 100_000 - rows.len() {
                return Err(format!(
                    "phase {}: positive cycles required, 100000 total limit",
                    i + 1
                ));
            }
            for name in ports.inputs.keys() {
                if !phase.drive.contains_key(*name) {
                    return Err(format!("phase {}: missing input {name}", i + 1));
                }
            }
            let mut drives = Vec::new();
            for (name, raw) in phase.drive {
                let width = *ports
                    .inputs
                    .get(name.as_str())
                    .ok_or_else(|| format!("phase {}: unknown input {name}", i + 1))?;
                let drive = Drive::bind(&ports, &raw, width, i == 0)
                    .map_err(|m| format!("phase {} drive.{name}: {m}", i + 1))?;
                drives.push((name, drive));
            }
            rows.extend(std::iter::repeat_n(i, phase.cycles));
            phases.push(Phase(drives));
        }
        // A tiny phase description can request the expansion of very wide
        // buses across many repeated steps. Charge declared port widths for
        // the input and both observations before materializing the trace.
        let mut row_bytes = ports.inputs.values().map(|w| w.div_ceil(8)).sum::<usize>()
            + 2 * ports.outputs.values().map(|w| w.div_ceil(8)).sum::<usize>();
        let mut names = BTreeSet::new();
        let mut scores = Vec::new();
        for raw in file.score {
            if matches!(raw.order, Order::Id) {
                return Err("order=id requires version=2".into());
            }
            if raw.name.is_empty() || !names.insert(raw.name.clone()) {
                return Err(format!("empty or duplicate scoreboard {:?}", raw.name));
            }
            let score = raw
                .bind(&ports)
                .map_err(|m| format!("score {}: {m}", raw.name))?;
            row_bytes += score
                .expected
                .iter()
                .map(|pin| pin.width.div_ceil(8))
                .sum::<usize>();
            scores.push(score);
        }
        if row_bytes.saturating_mul(rows.len()) > 64 << 20 {
            return Err(format!(
                "bench pin and scoreboard budget exceeds 64 MiB: {} steps of {row_bytes} bytes",
                rows.len()
            ));
        }
        names.clear();
        let mut crosses = Vec::new();
        for raw in file.cross {
            if raw.name.is_empty() || !names.insert(raw.name.clone()) {
                return Err(format!("empty or duplicate cross {:?}", raw.name));
            }
            crosses.push(
                raw.bind(&ports)
                    .map_err(|m| format!("cross {}: {m}", raw.name))?,
            );
        }
        Ok(Self {
            seed: file.seed,
            phases,
            rows,
            scores,
            crosses,
            reset,
            active_high: domain.active_high,
        })
    }
}
