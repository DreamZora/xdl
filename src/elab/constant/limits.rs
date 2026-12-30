//! Deterministic per-specialization limits, independent of CPU speed and memoization.
use super::*;
use std::cell::Cell;

const MAX_BITS: u64 = 1 << 20;
const MAX_STEPS: u64 = 1 << 22;
const MAX_WORK: u64 = 1 << 30;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub(crate) struct Cost {
    steps: u64,
    work: u64,
}

impl Cost {
    pub(super) fn since(self, start: Self) -> Self {
        Self {
            steps: self.steps - start.steps,
            work: self.work - start.work,
        }
    }

    pub(crate) fn charge_project(&mut self, cost: Self, at: Span) -> Result<()> {
        self.steps += cost.steps;
        self.work += cost.work;
        if self.steps > 16 * MAX_STEPS || self.work > 16 * MAX_WORK {
            return Err(Error::new(
                at,
                "E_LIMIT",
                "project compile-time evaluation budget exceeded",
            ));
        }
        Ok(())
    }
}

pub(crate) fn display(n: &BigUint) -> String {
    if n.bits() > 256 {
        format!("<{} bits>", n.bits())
    } else {
        n.to_string()
    }
}

pub(in crate::elab) fn literal(raw: &str, at: Span) -> Result<BigUint> {
    if raw.starts_with('-') {
        return Err(Error::new(
            at,
            "E_CONST",
            "expected a compile-time natural number",
        ));
    }
    let digits = raw.trim_start_matches('0');
    // Avoid converting an unbounded decimal string before checking its size.
    if digits.len() > 315_653 {
        return Err(Error::new(
            at,
            "E_LIMIT",
            "compile-time integer exceeds 1048576 bits",
        ));
    }
    if digits.is_empty() {
        return Ok(BigUint::ZERO);
    }
    // Generated coordinates are decimal literals too. Parsing them
    // through a dynamic radix buffer dominates small unrolled expressions.
    // Keep the ordinary parser for larger values and its full syntax.
    if digits.len() <= 19 {
        if let Ok(value) = digits.parse::<u64>() {
            return Ok(value.into());
        }
    }
    let n: BigUint = digits
        .parse()
        .map_err(|_| Error::new(at, "E_CONST", "invalid number"))?;
    check_bits(n.bits(), at)?;
    Ok(n)
}

pub(in crate::elab) fn check_bits(bits: u64, at: Span) -> Result<()> {
    if bits > MAX_BITS {
        return Err(Error::new(
            at,
            "E_LIMIT",
            "compile-time integer exceeds 1048576 bits",
        ));
    }
    Ok(())
}

#[derive(Default)]
pub(crate) struct Meter(Cell<Cost>);

impl Meter {
    pub(in crate::elab) fn cost(&self) -> Cost {
        self.0.get()
    }
    pub(super) fn try_charge(&self, cost: Cost) -> bool {
        let before = self.cost();
        let after = Cost {
            steps: before.steps + cost.steps,
            work: before.work + cost.work,
        };
        if after.steps > MAX_STEPS || after.work > MAX_WORK {
            return false;
        }
        self.0.set(after);
        true
    }
    pub(in crate::elab) fn step(&self, at: Span) -> Result<()> {
        if !self.try_charge(Cost { steps: 1, work: 0 }) {
            return Err(Error::new(
                at,
                "E_LIMIT",
                "compile-time evaluation exceeds 4194304 steps",
            ));
        }
        Ok(())
    }
    fn work(&self, work: u64, at: Span) -> Result<()> {
        if !self.try_charge(Cost { steps: 0, work }) {
            return Err(Error::new(
                at,
                "E_LIMIT",
                "compile-time integer work budget exceeded",
            ));
        }
        Ok(())
    }
    pub(in crate::elab) fn value(&self, n: &BigUint, at: Span) -> Result<()> {
        check_bits(n.bits(), at)?;
        self.work(n.bits(), at)
    }
    pub(in crate::elab) fn arithmetic(
        &self,
        op: Arithmetic,
        a: BigUint,
        b: BigUint,
        at: Span,
    ) -> Result<BigUint> {
        use Arithmetic::*;
        match op {
            Add => Ok(a + b),
            Sub if a >= b => Ok(a - b),
            Sub => Err(Error::new(at, "E_CONST", "negative elaboration value")),
            Mul => {
                if !a.is_zero() && !b.is_zero() {
                    check_bits(a.bits() + b.bits() - 1, at)?;
                    self.work(a.bits().div_ceil(64) * b.bits().div_ceil(64), at)?;
                }
                Ok(a * b)
            }
            Exact | Floor | Ceil => {
                if b.is_zero() {
                    return Err(Error::new(
                        at,
                        "E_DIV",
                        format!("division by zero: {} / 0", display(&a)),
                    ));
                }
                self.work(a.bits().div_ceil(64) * b.bits().div_ceil(64), at)?;
                if matches!(op, Exact) && !(&a % &b).is_zero() {
                    let (left, right) = (display(&a), display(&b));
                    return Err(Error::new(
                        at,
                        "E_DIV",
                        format!(
                            "expected exact division, got {left} / {right}. \
                            Use $floor_div or $ceil_div to round explicitly"
                        ),
                    ));
                }
                if matches!(op, Ceil) {
                    Ok((a + &b - 1u8) / b)
                } else {
                    Ok(a / b)
                }
            }
        }
    }
}
