//! Naturals stay unsized until connected to hardware of a known type.
use super::*;
use crate::ir::{Bin, Node};
use crate::syntax::ExprKind;

pub(super) enum Value {
    #[cfg(feature = "named-data")]
    Packed(Id, crate::ir::SharedLayout),
    Natural(BigUint, Span),
    Hardware(Id),
}

impl Value {
    pub(super) fn node(self, at: Span) -> Result<Id> {
        match self {
            #[cfg(feature = "named-data")]
            Value::Packed(_, layout) => Err(super::data::need_pack(at, &layout)),
            Value::Hardware(id) => Ok(id),
            _ => Err(Error::new(
                at,
                "E_TYPE",
                "expected hardware data, got a constant without a target width. \
                 Use a typed signal or assign the constant to a typed destination",
            )),
        }
    }
}

impl Builder {
    pub(super) fn node(&mut self, at: Span, ty: Type, op: Op) -> Id {
        let id = self.design.nodes.len();
        self.design.nodes.push(Node { at, ty, op });
        id
    }

    fn constant_call(&self, name: &str) -> bool {
        syntax::constant_builtin(name)
            || (matches!(name, "bits" | "exact_div") && !self.callables.contains(name))
    }

    // The same constant operations are legal inside a data expression and
    // in a width or parameter. Never resolve hardware or build IR here:
    // caller arguments are checked before entering any sync block.
    pub(super) fn natural(&self, e: &Expr) -> Result<BigUint> {
        let at = e.at;
        let nonconstant = || Error::new(at, "E_CONST", "expected a compile-time natural number");
        match &e.kind {
            ExprKind::PackedWidth(ty) => self.packed_width(ty, at),
            ExprKind::Number(raw) => raw
                .parse()
                .map_err(|_| Error::new(at, "E_CONST", "invalid number")),
            #[cfg(feature = "named-data")]
            ExprKind::Ref(name)
                if name
                    .split_once('.')
                    .is_some_and(|(kind, _)| self.types.contains_key(kind)) =>
            {
                Err(Error::new(
                    at,
                    "E_TYPE",
                    format!("{name} is a named variant, use the enum type for this destination"),
                ))
            }
            ExprKind::Ref(name) => self.constants.get(name).cloned().ok_or_else(|| {
                if self.index.contains_key(name) {
                    Error::new(
                        at,
                        "E_CONST",
                        format!("expected a compile-time natural number, got signal {name}"),
                    )
                } else {
                    Error::new(at, "E_NAME", format!("unknown or unreadable value {name}"))
                }
            }),
            ExprKind::Binary(op, a, b) if natural_operator(op) => {
                let (x, y) = (self.natural(a)?, self.natural(b)?);
                match op.as_str() {
                    "+" => Ok(x + y),
                    "*" => Ok(x * y),
                    "/" => divide(x, y, Division::Exact, at),
                    _ if x >= y => Ok(x - y),
                    _ => Err(Error::new(at, "E_CONST", "negative elaboration value")),
                }
            }
            ExprKind::Call(name, args) => match (name.as_str(), args.as_slice()) {
                _ if self.callables.contains(name) => Err(nonconstant()),
                ("$uint_bits" | "$bits" | "bits", [n]) => Ok(self.natural(n)?.bits().max(1).into()),
                ("exact_div" | "$floor_div" | "$ceil_div", [x, y]) => {
                    let mode = match name.as_str() {
                        "$floor_div" => Division::Floor,
                        "$ceil_div" => Division::Ceil,
                        _ => Division::Exact,
                    };
                    divide(self.natural(x)?, self.natural(y)?, mode, at)
                }
                #[cfg(feature = "full-product")]
                ("umul" | "smul", [_, _]) => Err(nonconstant()),
                #[cfg(feature = "static-generate")]
                (syntax::INDEXED, _) => Err(nonconstant()),
                ("slice", [_, _, _]) | ("bit_at" | "cat", [_, _]) => Err(nonconstant()),
                #[cfg(feature = "word-ops")]
                ("shl" | "shr" | "sar" | "repeat", [_, _]) => Err(nonconstant()),
                _ => Err(invalid_call(at, name, args)),
            },
            _ => Err(nonconstant()),
        }
    }

    pub(super) fn fit(&mut self, v: Value, ty: Type, at: Span) -> Result<Id> {
        match v {
            #[cfg(feature = "named-data")]
            Value::Packed(_, layout) => Err(super::data::need_pack(at, &layout)),
            Value::Natural(n, loc) if n.bits() > ty.width() as u64 => Err(Error::new(
                loc,
                "E_RANGE",
                format!("{n} does not fit {ty:?}"),
            )),
            Value::Natural(n, loc) => Ok(self.node(loc, ty, Op::Const(n))),
            Value::Hardware(i) if self.design.nodes[i].ty == ty => Ok(i),
            Value::Hardware(i) => Err(Error::new(
                at,
                "E_TYPE",
                format!("expected {ty:?}, got {:?}", self.design.nodes[i].ty),
            )),
        }
    }

    fn pair(
        &mut self,
        a: Value,
        b: Value,
        hint: Option<Type>,
        op: &str,
        at: Span,
    ) -> Result<(Id, Id, Type)> {
        let ty = match (&a, &b) {
            (Value::Hardware(id), _) | (_, Value::Hardware(id)) => self.design.nodes[*id].ty,
            _ => hint.ok_or_else(|| {
                let help = if op == "?" {
                    "Use a typed branch or assign the selection to a typed destination"
                } else {
                    "Give one operand a hardware type. The result type cannot determine operand widths"
                };
                Error::new(
                    at,
                    "E_TYPE",
                    format!("cannot infer width of two untyped operands of '{op}'. {help}"),
                )
            })?,
        };
        Ok((self.fit(a, ty, at)?, self.fit(b, ty, at)?, ty))
    }

    pub(super) fn expr(&mut self, e: &Expr, hint: Option<Type>) -> Result<Value> {
        let at = e.at;
        let id = match &e.kind {
            ExprKind::Number(_) | ExprKind::PackedWidth(_) => {
                return Ok(Value::Natural(self.natural(e)?, at))
            }
            ExprKind::Ref(name) => {
                if let Some(n) = self.constants.get(name) {
                    return Ok(Value::Natural(n.clone(), at));
                }
                #[cfg(feature = "named-data")]
                if !self.types.is_empty() || !self.design.layouts.is_empty() {
                    if let Some(value) = self.data_reference(name, at)? {
                        return Ok(value);
                    }
                }
                self.reference(name, at)?
            }
            ExprKind::Not(arg) => {
                let a = self.expr(arg, Some(Type::Bit))?;
                let id = self.fit(a, Type::Bit, at)?;
                self.node(at, Type::Bit, Op::Not(id))
            }
            ExprKind::Mux(c, a, b) => {
                // A nested select driving this pin has a bit destination,
                // independent of the width (or lack of a hint) on the arms.
                let cond = self.expr(c, Some(Type::Bit))?;
                let cond = self.fit(cond, Type::Bit, at)?;
                let yes = self.expr(a, hint)?;
                let no = self.expr(b, hint)?;
                #[cfg(feature = "named-data")]
                if let Some((y, n, layout)) = super::data::common(&yes, &no, at)? {
                    let id = self.node(at, Type::Uint(layout.width), Op::Mux(cond, y, n));
                    return Ok(Value::Packed(id, layout));
                }
                let (yes, no, ty) = self.pair(yes, no, hint, "?", at)?;
                self.node(at, ty, Op::Mux(cond, yes, no))
            }
            ExprKind::Call(f, _) if self.constant_call(f) => {
                return Ok(Value::Natural(self.natural(e)?, at));
            }
            ExprKind::Call(f, args) => return self.call(f, args, at),
            ExprKind::Binary(op, _, _) if natural_operator(op) => {
                return Ok(Value::Natural(self.natural(e)?, at));
            }
            ExprKind::Binary(op, a, b) => {
                let lhs = self.expr(a, None)?;
                let rhs = self.expr(b, None)?;
                #[cfg(feature = "named-data")]
                if let Some((a, b, layout)) = super::data::common(&lhs, &rhs, at)? {
                    let operation = match op.as_str() {
                        "==" => Bin::Eq,
                        "!=" => Bin::Ne,
                        _ => return Err(super::data::need_pack(at, &layout)),
                    };
                    return Ok(Value::Hardware(self.node(
                        at,
                        Type::Bit,
                        Op::Binary(operation, a, b),
                    )));
                }
                let (a, b, ty) = self.pair(lhs, rhs, None, op, at)?;
                let (kind, result) = match op.as_str() {
                    "+%" | "+&" | "-%" if ty == Type::Bit => {
                        return Err(Error::new(
                            at,
                            "E_TYPE",
                            "arithmetic requires uint operands",
                        ))
                    }
                    "+%" => (Bin::AddWrap, ty),
                    "-%" => (Bin::SubWrap, ty),
                    "+&" => (Bin::AddWide, widen(ty.width(), 1, at)?),
                    "&" => (Bin::And, ty),
                    "|" => (Bin::Or, ty),
                    "^" => (Bin::Xor, ty),
                    "==" => (Bin::Eq, Type::Bit),
                    "!=" => (Bin::Ne, Type::Bit),
                    "<" => (Bin::Lt, Type::Bit),
                    "<=" => (Bin::Le, Type::Bit),
                    ">" => (Bin::Gt, Type::Bit),
                    ">=" => (Bin::Ge, Type::Bit),
                    _ => return Err(Error::new(at, "E_TYPE", format!("invalid operator {op}"))),
                };
                self.node(at, result, Op::Binary(kind, a, b))
            }
        };
        Ok(Value::Hardware(id))
    }

    fn call(&mut self, name: &str, args: &[Expr], at: Span) -> Result<Value> {
        #[cfg(feature = "named-data")]
        if let Some(layout) = self.types.get(name).cloned() {
            return self.construct(&layout, args, at);
        }
        let id = match (name, args) {
            #[cfg(feature = "named-data")]
            ("pack" | "enum_valid", [x]) => self.pack_data(x, at, name == "enum_valid")?,
            #[cfg(feature = "word-ops")]
            ("shl" | "shr" | "sar" | "repeat", [x, k]) => self.word_call(name, x, k, at)?,
            #[cfg(feature = "full-product")]
            ("umul" | "smul", [x, y]) => {
                let mut operand = |v: &Expr| -> Result<(Id, usize)> {
                    let id = self.expr(v, None)?.node(v.at)?;
                    match self.design.nodes[id].ty {
                        Type::Uint(w) => Ok((id, w)),
                        _ => Err(Error::new(v.at, "E_TYPE", "product operands must be uint")),
                    }
                };
                let (a, aw) = operand(x)?;
                let (b, bw) = operand(y)?;
                let op = if name == "smul" { Bin::SMul } else { Bin::UMul };
                self.node(at, widen(aw, bw, at)?, Op::Binary(op, a, b))
            }
            #[cfg(feature = "static-generate")]
            (syntax::INDEXED, args) => return self.indexed_ref(at, args),
            ("slice", [v, hi, _]) | ("bit_at", [v, hi]) => {
                let id = self.expr(v, None)?.node(at)?;
                let width = self.design.nodes[id].ty.width();
                let hi = self.natural(hi)?;
                let lo = if name == "slice" {
                    self.natural(&args[2])?
                } else {
                    hi.clone()
                };
                if hi >= width.into() || lo > hi {
                    return Err(Error::new(
                        at,
                        "E_RANGE",
                        format!("invalid slice [{hi}:{lo}] of {width} bits"),
                    ));
                }
                let low = lo.to_usize().unwrap();
                let ty = if name == "slice" {
                    Type::Uint(hi.to_usize().unwrap() - low + 1)
                } else {
                    Type::Bit
                };
                self.node(at, ty, Op::Slice { value: id, low })
            }
            ("cat", [x, y]) => {
                let a = self.expr(x, None)?.node(at)?;
                let b = self.expr(y, None)?.node(at)?;
                let out = widen(
                    self.design.nodes[a].ty.width(),
                    self.design.nodes[b].ty.width(),
                    at,
                )?;
                self.node(at, out, Op::Binary(Bin::Cat, a, b))
            }
            #[cfg(feature = "pure-functions")]
            _ if self.functions.contains(name) => return self.invoke(name, args, at),
            _ => return Err(invalid_call(at, name, args)),
        };
        Ok(Value::Hardware(id))
    }
}

pub(super) fn natural_operator(op: &str) -> bool {
    matches!(op, "+" | "-" | "*" | "/")
}

enum Division {
    Exact,
    Floor,
    Ceil,
}

fn divide(a: BigUint, b: BigUint, mode: Division, at: Span) -> Result<BigUint> {
    if b.is_zero() {
        return Err(Error::new(
            at,
            "E_DIV",
            format!("division by zero: {a} / {b}"),
        ));
    }
    match mode {
        Division::Exact if !(&a % &b).is_zero() => Err(Error::new(
            at,
            "E_DIV",
            format!("expected exact division, got {a} / {b}. Use $floor_div or $ceil_div to round explicitly"),
        )),
        Division::Exact | Division::Floor => Ok(a / b),
        // Natural numbers are arbitrary precision; adding b - 1 cannot wrap.
        Division::Ceil => Ok((a + &b - 1u8) / b),
    }
}

fn invalid_call(at: Span, name: &str, args: &[Expr]) -> Error {
    Error::new(
        at,
        "E_CALL",
        format!("unknown function or wrong arity: {name}/{}", args.len()),
    )
}

fn widen(a: usize, b: usize, at: Span) -> Result<Type> {
    a.checked_add(b)
        .map(Type::Uint)
        .ok_or_else(|| Error::new(at, "E_RANGE", "width overflow"))
}
