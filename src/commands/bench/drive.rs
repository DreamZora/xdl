//! Sampling and feedback: inputs for a step see only the preceding row.
//! Seed each source step independently so reduction can skip rows without
//! silently reassigning every subsequent draw.
use super::plan::{literal, Condition, Pin, Ports, Read};
use num_bigint::BigUint;
use num_traits::ToPrimitive;
use xumi::sim::Values;

struct Random(u64);

impl Random {
    // SplitMix64 is used for deterministic test vectors.
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9e3779b97f4a7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
        z ^ (z >> 31)
    }

    fn through(&mut self, max: &BigUint) -> BigUint {
        let bits = max.bits() as usize;
        loop {
            let words = (0..bits)
                .step_by(32)
                .map(|offset| (self.next() >> 32) as u32 >> 32usize.saturating_sub(bits - offset))
                .collect();
            let value = BigUint::new(words);
            if &value <= max {
                return value;
            }
        }
    }
}

pub(super) struct Phase(pub Vec<(String, Drive)>);

impl Phase {
    pub fn inputs(
        &self,
        seed: u64,
        source_step: usize,
        last: Option<&impl Read>,
    ) -> Result<Values, String> {
        let mut sequence = Random(seed ^ ((source_step as u64) << 32));
        self.0
            .iter()
            .map(|(k, drive)| {
                let value = drive.sample(last, &mut Random(sequence.next()))?;
                Ok((k.clone(), value))
            })
            .collect()
    }
}

pub(super) enum Drive {
    Fixed(BigUint),
    Previous(Pin),
    Range(BigUint, BigUint),
    Choice(Vec<BigUint>),
    If(Condition, Box<Self>, Box<Self>),
}

impl Drive {
    pub fn bind(
        ports: &Ports<'_>,
        raw: &toml::Value,
        width: usize,
        initial: bool,
    ) -> Result<Self, String> {
        Self::parse(ports, raw, width, initial, 0)
    }

    fn parse(
        ports: &Ports<'_>,
        raw: &toml::Value,
        width: usize,
        initial: bool,
        depth: usize,
    ) -> Result<Self, String> {
        if depth > 16 {
            return Err("drive nesting exceeds 16".into());
        }
        if let Some(path) = raw.as_str().filter(|s| s.starts_with("prev.")) {
            if initial {
                return Err("first phase has no previous observation".into());
            }
            let pin = Pin::bind(ports, path, true)?;
            if pin.width != width {
                return Err(format!(
                    "expected {width} bits, {path} has {} bits",
                    pin.width
                ));
            }
            return Ok(Self::Previous(pin));
        }
        let Some(table) = raw.as_table() else {
            return literal(raw, width).map(Self::Fixed);
        };
        if table.len() == 1 {
            if let Some(list) = table.get("choose").and_then(toml::Value::as_array) {
                if list.is_empty() {
                    return Err("empty choice".into());
                }
                return Ok(Self::Choice(
                    list.iter()
                        .map(|v| literal(v, width))
                        .collect::<Result<_, _>>()?,
                ));
            }
            if let Some(list) = table.get("range").and_then(toml::Value::as_array) {
                let [min, max] = list.as_slice() else {
                    return Err("expected inclusive [min, max] range".into());
                };
                let low = literal(min, width)?;
                let high = literal(max, width)?;
                if low > high {
                    return Err("minimum exceeds maximum".into());
                }
                let span = high - &low;
                return Ok(Self::Range(low, span));
            }
        }
        if let (3, Some(test), Some(yes), Some(no)) = (
            table.len(),
            table.get("when").and_then(toml::Value::as_table),
            table.get("then"),
            table.get("else"),
        ) {
            if initial {
                return Err("first phase has no previous observation".into());
            }
            return Ok(Self::If(
                Condition::bind(ports, test, true)?,
                Box::new(Self::parse(ports, yes, width, false, depth + 1)?),
                Box::new(Self::parse(ports, no, width, false, depth + 1)?),
            ));
        }
        Err("expected choose, range, or when/then/else".into())
    }

    fn sample(&self, last: Option<&impl Read>, rng: &mut Random) -> Result<BigUint, String> {
        Ok(match self {
            Self::Fixed(n) => n.clone(),
            Self::Previous(pin) => last.expect("previous observation").value(pin)?.clone(),
            Self::Range(low, span) => low + rng.through(span),
            Self::Choice(values) => {
                let index = rng.through(&BigUint::from(values.len() - 1));
                values[index.to_usize().unwrap()].clone()
            }
            Self::If(cond, yes, no) => {
                let branch = if cond.matches(last.expect("previous observation"))? {
                    yes
                } else {
                    no
                };
                return branch.sample(last, rng);
            }
        })
    }
}
