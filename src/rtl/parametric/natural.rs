//! Compile-time arithmetic. Keep the incoming SV parameter untyped so its
//! value and sign survive until checked. Only *validated dimensions* narrow.
use super::*;
use num_bigint::BigUint;

fn literal(raw: &str, at: Span) -> Result<String> {
    let n = raw
        .parse::<BigUint>()
        .map_err(|_| unsupported(at, "expected a natural number"))?;
    Ok(format!("{}'d{}", n.bits().max(1), n))
}

impl Emitter {
    pub(super) fn value(&mut self, expr: &Expr, kind: ConstType) -> Result<String> {
        match kind {
            ConstType::Bool => self.condition(expr),
            _ => self.natural(expr),
        }
    }

    pub(super) fn parameters(&mut self, m: &Module) -> Result<()> {
        for ((name, default), kind) in m.params.iter().zip(&m.param_kinds) {
            let value = self.value(default, *kind)?;
            let key = ident(&name.text);
            self.header
                .push((name.at, format!("parameter {key} = {value}")));
            self.constants
                .insert(name.text.clone(), (*kind, key.to_string()));
            let range = match kind {
                ConstType::Nat => format!("{key} >= 0"),
                ConstType::Pos if matches!(default.kind, ExprKind::Number(_)) => {
                    format!("{key} > 0")
                }
                ConstType::Pos => format!("{key} > 0 && {value} > 0"),
                ConstType::Bool => format!("({key} == 0 || {key} == 1)"),
            };
            self.require(
                name.at,
                "PARAMETER",
                format!("(^{key} !== 1'bx) && {range}"),
            );
        }
        for (name, expression) in m.derived.iter().chain(&m.constants) {
            let value = self.natural(expression)?;
            self.header.push((
                name.at,
                format!("localparam {} = {value}", ident(&name.text)),
            ));
            self.constants.insert(
                name.text.clone(),
                (ConstType::Nat, ident(&name.text).into_owned()),
            );
        }
        for clause in &m.constraints {
            let condition = self.condition(clause)?;
            self.require(clause.at, "WHERE", condition);
        }
        if !m.verified.is_empty() {
            let mut groups = Vec::new();
            for group in &m.verified {
                let mut terms = Vec::new();
                for rule in group {
                    // @verified always compares a parameter against a
                    // literal, even if another parameter is named true.
                    let ExprKind::Binary(op, left, right) = &rule.kind else {
                        return Err(unsupported(rule.at, "expected verified comparison"));
                    };
                    let term = if self.boolean(left) {
                        let lhs = self.condition(left)?;
                        let rhs = match &right.kind {
                            ExprKind::Ref(key) if key == "true" => "1'b1",
                            ExprKind::Ref(key) if key == "false" => "1'b0",
                            _ => return Err(unsupported(right.at, "expected boolean literal")),
                        };
                        format!("({lhs} {op} {rhs})")
                    } else {
                        self.condition(rule)?
                    };
                    terms.push(term);
                }
                groups.push(format!("({})", terms.join(" && ")));
            }
            let at = m.verified[0][0].at;
            self.body.push((at, "`ifndef SYNTHESIS".into()));
            self.body.push((
                at,
                format!(
                    "  if (!({})) initial $display(\"NOTICE N_UNVERIFIED_PARAMS: %m\");",
                    groups.join(" || ")
                ),
            ));
            self.body.push((at, "`endif".into()));
        }
        Ok(())
    }

    fn boolean(&self, e: &Expr) -> bool {
        match &e.kind {
            ExprKind::Ref(name) => match self.constants.get(name) {
                Some((kind, _)) => *kind == ConstType::Bool,
                None => matches!(name.as_str(), "true" | "false"),
            },
            ExprKind::Not(_) => true,
            ExprKind::Binary(op, _, _) => {
                matches!(op.as_str(), "==" | "!=" | "<" | ">" | "<=" | ">=")
            }
            _ => false,
        }
    }

    pub(super) fn condition(&mut self, e: &Expr) -> Result<String> {
        match &e.kind {
            ExprKind::Ref(name) if self.boolean(e) => {
                Ok(if let Some((_, value)) = self.constants.get(name) {
                    value.clone()
                } else if name == "true" {
                    "1'b1".into()
                } else {
                    "1'b0".into()
                })
            }
            ExprKind::Not(expr) => Ok(format!("!({})", self.condition(expr)?)),
            ExprKind::Binary(op, a, b)
                if matches!(op.as_str(), "==" | "!=" | "<" | ">" | "<=" | ">=") =>
            {
                let (left, right) =
                    if self.boolean(a) && self.boolean(b) && matches!(op.as_str(), "==" | "!=") {
                        (self.condition(a)?, self.condition(b)?)
                    } else {
                        (self.natural(a)?, self.natural(b)?)
                    };
                Ok(format!("({left} {op} {right})"))
            }
            _ => Err(unsupported(
                e.at,
                "expected a static comparison or boolean switch",
            )),
        }
    }

    pub(super) fn natural(&mut self, e: &Expr) -> Result<String> {
        let at = e.at;
        let expression = match &e.kind {
            ExprKind::Number(raw) => return literal(raw, at),
            ExprKind::Ref(name) if self.constants.contains_key(name) && !self.boolean(e) => {
                return Ok(format!("$unsigned({})", self.constants[name].1))
            }
            ExprKind::Binary(op, left, right) => {
                let a = self.natural(left)?;
                let b = self.natural(right)?;
                match op.as_str() {
                    "+" => format!("({{1'b0, {a}}} + {{1'b0, {b}}})"),
                    "-" => {
                        self.require(at, "SUBTRACTION", format!("{a} >= {b}"));
                        format!("({a} - {b})")
                    }
                    // SV normally keeps only max(width(a),width(b)) bits.
                    "*" => format!("({{ {{$bits({b}){{1'b0}}}}, {a} }} * {b})"),
                    "/" => self.divide(at, op, a, b),
                    _ => return Err(unsupported(at, "unsupported static operator")),
                }
            }
            ExprKind::Call(name, args) => match (name.as_str(), args.as_slice()) {
                ("$uint_bits" | "$bits" | "bits", [arg]) => {
                    let n = self.natural(arg)?;
                    format!("({n} == 0 ? 1 : $clog2({{1'b0, {n}}} + 1'b1))")
                }
                ("exact_div" | "$floor_div" | "$ceil_div", [a, b]) => {
                    let a = self.natural(a)?;
                    let b = self.natural(b)?;
                    self.divide(at, name, a, b)
                }
                _ => {
                    return Err(unsupported(
                        at,
                        format!("unsupported constant function {name}"),
                    ))
                }
            },
            _ => return Err(unsupported(at, "expected a static natural expression")),
        };
        Ok(self.local(at, expression))
    }

    fn divide(&mut self, at: Span, op: &str, a: String, b: String) -> String {
        // Keep even an invalid instantiation finite and well-defined until
        // its generate guard is elaborated by the receiving tool.
        self.require(at, "DIVISOR", format!("{b} != 0"));
        let safe = self.local(at, format!("({b} == 0 ? 1'b1 : {b})"));
        match op {
            "$ceil_div" => format!("(({a} / {safe}) + (({a} % {safe}) != 0))"),
            "$floor_div" => format!("({a} / {safe})"),
            _ => {
                self.require(at, "EXACT_DIVISION", format!("({a} % {safe}) == 0"));
                format!("({a} / {safe})")
            }
        }
    }

    pub(super) fn dimension(&mut self, at: Span, size: String, limit: u32) -> String {
        let valid = format!("({size} > 0 && {size} <= {limit})");
        self.require(at, "WIDTH", valid.clone());
        self.named_local(at, "size", format!("({valid} ? 32'({size}) : 1)"))
    }
}
