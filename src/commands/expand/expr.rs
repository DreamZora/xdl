//! Integer-only template controls. Parse all branches, but only evaluate selected ones.
use super::{Parameters, Value};

const MAX: i64 = i32::MAX as i64;

fn number(value: i64) -> Result<u32, String> {
    if !(0..=MAX).contains(&value) {
        Err(format!(
            "E_STATIC: expected integer in 0..{MAX}, got {value}"
        ))
    } else {
        Ok(value as u32)
    }
}

pub(super) fn decimal(s: &str) -> Result<u32, String> {
    if !(1..=10).contains(&s.len()) || !s.bytes().all(|c| c.is_ascii_digit()) {
        return Err(format!("E_PARAM: expected a decimal integer, got {s:?}"));
    }
    number(s.parse().unwrap())
}

pub(super) fn name(s: &str) -> bool {
    // The v1 format reserves the original template parser's keywords.
    const RESERVED: &str = "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield";
    (1..=63).contains(&s.len())
        && !s.as_bytes()[0].is_ascii_digit()
        && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
        && !RESERVED.split(' ').any(|k| k == s)
}

#[derive(Default)]
pub(super) struct Scope<'a> {
    pub params: Parameters,
    pub axes: Vec<(&'a str, u32, u32)>, // name, current coordinate, exclusive bound
}

impl Scope<'_> {
    pub fn get(&self, key: &str) -> Option<u32> {
        match self.params.get(key) {
            Some(Value::Scalar(n)) => Some(*n),
            Some(Value::Column(_)) => None,
            None => self.axes.iter().find(|a| a.0 == key).map(|a| a.1),
        }
    }
}

pub(super) enum Expr<'a> {
    Value(u32),
    Ref(&'a str),
    Cell(&'a str, Box<Expr<'a>>),
    Neighbor(&'a str, i64),
    Binary(&'a str, Box<Expr<'a>>, Box<Expr<'a>>),
}

fn literal(text: &str) -> Result<u32, String> {
    let radix = match text.get(..2) {
        Some("0x" | "0X") => 16,
        Some("0b" | "0B") => 2,
        Some("0o" | "0O") => 8,
        _ => 10,
    };
    let digits = if radix == 10 { text } else { &text[2..] };
    let invalid = || format!("E_EXPR: invalid integer {text:?}");
    if digits.ends_with('_') || digits.contains("__") {
        return Err(invalid());
    }
    let normalized = digits.replace('_', "");
    let n = i64::from_str_radix(&normalized, radix).map_err(|e| {
        if e.kind() == &std::num::IntErrorKind::PosOverflow {
            format!("E_STATIC: expected integer in 0..{MAX}, got {text}")
        } else {
            invalid()
        }
    })?;
    if radix == 10 && text.starts_with('0') && n != 0 {
        return Err(invalid());
    }
    number(n)
}

impl<'a> Expr<'a> {
    pub fn parse(text: &'a str, scope: &Scope, condition: bool) -> Result<Self, String> {
        let text = text.trim();
        if !(1..=256).contains(&text.len()) || !text.is_ascii() {
            return Err(format!("E_EXPR: invalid expression {text:?}"));
        }
        Self::part(text, scope, condition, 0)
    }

    // Split at the last outermost operator of lowest precedence. Parentheses
    // group operands without adding to the expression tree depth.
    fn part(mut text: &'a str, scope: &Scope, condition: bool, depth: u8) -> Result<Self, String> {
        if depth > 32 {
            return Err("E_QUOTA: static expression too deep".into());
        }
        let mut op = None;
        loop {
            text = text.trim();
            let mut outer = text.starts_with('(');
            let mut nesting = Vec::new();
            let mut precedence = 4;
            let mut i = 0;
            let invalid = || format!("E_EXPR: invalid expression {text:?}");
            while i < text.len() {
                let c = text.as_bytes()[i];
                match c {
                    b'(' | b'[' => nesting.push(c),
                    b')' | b']' => {
                        if nesting.pop() != Some(if c == b')' { b'(' } else { b'[' }) {
                            return Err(invalid());
                        }
                        if nesting.is_empty() && i + 1 < text.len() {
                            outer = false;
                        }
                    }
                    _ if !nesting.is_empty() => (),
                    b'+' | b'-' | b'*' | b'%' | b'<' | b'>' | b'!' | b'=' => {
                        let rank = match c {
                            b'*' | b'%' => 3,
                            b'+' | b'-' => 2,
                            _ => 1,
                        };
                        let len = if rank == 1 && text.as_bytes().get(i + 1) == Some(&b'=') {
                            2
                        } else if matches!(c, b'!' | b'=') {
                            return Err(invalid());
                        } else {
                            1
                        };
                        if rank == 1 && (!condition || precedence == 1) {
                            return Err(
                                "E_EXPR: expected a single comparison in #if or #require".into()
                            );
                        }
                        if rank <= precedence {
                            precedence = rank;
                            op = Some((i, len));
                        }
                        i += len - 1;
                    }
                    _ => (),
                }
                i += 1;
            }
            if !nesting.is_empty() || text.is_empty() {
                return Err(invalid());
            }
            if !outer {
                if condition && precedence != 1 {
                    return Err("E_EXPR: expected a single integer comparison".into());
                }
                break;
            }
            text = &text[1..text.len() - 1];
        }
        if let Some((i, len)) = op {
            let next = if condition { 0 } else { depth + 1 };
            return Ok(Self::Binary(
                &text[i..i + len],
                Box::new(Self::part(&text[..i], scope, false, next)?),
                Box::new(Self::part(&text[i + len..], scope, false, next)?),
            ));
        }
        if let Some((key, rest)) = text.split_once('[') {
            let key = key.trim();
            let shift = rest.strip_suffix(']').unwrap_or("").trim();
            if matches!(scope.params.get(key), Some(Value::Column(_))) {
                let index = Self::part(shift, scope, false, depth + 1)?;
                return Ok(Self::Cell(key, Box::new(index)));
            }
            let error = "E_INDEX: expected loop coordinate with signed offset, e.g. r[-1]";
            if !scope.axes.iter().any(|a| a.0 == key) || !shift.starts_with(['+', '-']) {
                return Err(error.into());
            }
            let offset = shift[1..].trim();
            if !offset.as_bytes().first().is_some_and(u8::is_ascii_digit) {
                return Err(error.into());
            }
            let n = i64::from(literal(offset)?);
            if n == 0 {
                return Err(error.into());
            }
            return Ok(Self::Neighbor(
                key,
                if shift.starts_with('-') { -n } else { n },
            ));
        }
        if text.as_bytes().first().is_some_and(u8::is_ascii_digit) {
            literal(text).map(Self::Value)
        } else if scope.get(text).is_some() {
            Ok(Self::Ref(text))
        } else if name(text) || matches!(text, "True" | "False" | "None") {
            Err(format!(
                "E_STATIC: unknown parameter or coordinate {text:?}"
            ))
        } else {
            Err(format!("E_EXPR: invalid integer expression {text:?}"))
        }
    }

    pub fn eval(&self, scope: &Scope) -> Result<u32, String> {
        match self {
            Self::Value(n) => Ok(*n),
            Self::Ref(key) => Ok(scope.get(key).unwrap()),
            Self::Cell(key, offset) => {
                let index = offset.eval(scope)? as usize;
                let Value::Column(values) = &scope.params[*key] else {
                    unreachable!()
                };
                values.get(index).copied().ok_or_else(|| {
                    format!(
                        "E_INDEX: {key}[{index}] outside column of length {}",
                        values.len()
                    )
                })
            }
            Self::Neighbor(key, shift) => {
                let (_, index, limit) = *scope.axes.iter().find(|a| a.0 == *key).unwrap();
                let n = i64::from(index) + shift;
                if !(0..i64::from(limit)).contains(&n) {
                    Err(format!(
                        "E_INDEX: {key} neighbor {n} outside 0..{}",
                        limit - 1
                    ))
                } else {
                    Ok(n as u32)
                }
            }
            Self::Binary(op, left, right) => {
                let l = i64::from(left.eval(scope)?);
                let r = i64::from(right.eval(scope)?);
                let condition = match *op {
                    "+" => return number(l + r),
                    "-" => return number(l - r),
                    "*" => {
                        return number(
                            l.checked_mul(r)
                                .ok_or("E_STATIC: integer product overflow")?,
                        )
                    }
                    "%" if r == 0 => return Err("E_STATIC: remainder by zero".into()),
                    "%" => return number(l % r),
                    "==" => l == r,
                    "!=" => l != r,
                    ">" => l > r,
                    ">=" => l >= r,
                    "<" => l < r,
                    "<=" => l <= r,
                    _ => unreachable!(),
                };
                Ok(u32::from(condition))
            }
        }
    }
}
