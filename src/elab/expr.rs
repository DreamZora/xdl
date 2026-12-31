//! Integer literals stay unsized until connected to hardware of a known type.
use super::*;
use crate::ir::{Bin, Node};
use crate::syntax::ExprKind;

pub(super) enum Value {
    #[cfg(feature = "named-data")]
    Packed(Id, crate::ir::SharedLayout),
    Natural(BigUint, Span),
    Negative(BigUint, Span),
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

    pub(super) fn constant_call(&self, name: &str) -> bool {
        self.const_id(name).is_some()
            || syntax::constant_builtin(name)
            || (matches!(name, "bits" | "exact_div") && !self.callables.contains(name))
    }

    // Avoid duplicate subexpressions in recursive RTL printers. '$' cannot
    // occur in identifiers from source. Preserve the call span and domain.
    pub(super) fn word_wire(&mut self, label: &str, bind: Id, at: Span) -> Result<Id> {
        let node = &self.design.nodes[bind];
        if matches!(node.op, Op::Ref(_) | Op::Const(_)) {
            return Ok(bind);
        }
        let ty = node.ty;
        let text = format!("xumi${label}${}", self.design.signals.len());
        self.signal(
            &Name {
                text: text.clone(),
                at,
            },
            ty,
            Role::Let { bind },
        )?;
        Ok(self.node(at, ty, Op::Ref(text)))
    }

    // The same constant operations are legal inside a data expression and
    // in a width or parameter. Never resolve hardware or build IR here:
    // caller arguments are checked before entering any sync block.
    pub(super) fn natural(&self, e: &Expr) -> Result<BigUint> {
        self.meter.step(e.at)?;
        let n = self.eval_natural(e)?;
        self.meter.value(&n, e.at)?;
        Ok(n)
    }

    fn eval_natural(&self, e: &Expr) -> Result<BigUint> {
        let at = e.at;
        let nonconstant = || Error::new(at, "E_CONST", "expected a compile-time natural number");
        match &e.kind {
            ExprKind::PackedWidth(ty) => self.packed_width(ty, at),
            ExprKind::Number(raw) => constant::literal(raw, at),
            #[cfg(feature = "named-data")]
            ExprKind::Ref(name)
                if name
                    .split_once('.')
                    .is_some_and(|(kind, _)| self.types.contains_key(kind)) =>
            {
                Err(Error::new(
                    at,
                    "E_TYPE",
                    format!("{name} is a named value, not a compile-time natural number"),
                ))
            }
            ExprKind::Ref(name) if self.design.bool_parameters.contains_key(name) => Err(Error::new(
                at, "E_CONST", format!("expected a compile-time natural number, got bool {name}"))),
            ExprKind::Ref(name) if self.lists.contains_key(name) => Err(lists::need_scalar(name, at)),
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
                self.meter
                    .arithmetic(constant::Arithmetic::from_token(op).unwrap(), x, y, at)
            }
            ExprKind::Call(name, args) if syntax::list_builtin(name) => {
                self.query_list(name, args, at)
            }
            ExprKind::Call(name, args) if self.const_id(name).is_some() => {
                self.const_invoke(self.const_id(name).unwrap(), args, at, false)
            }
            ExprKind::Call(name, args) => match (name.as_str(), args.as_slice()) {
                _ if self.callables.contains(name) => Err(nonconstant()),
                ("$uint_bits" | "$bits" | "bits", [n]) => Ok(self.natural(n)?.bits().max(1).into()),
                ("exact_div" | "$floor_div" | "$ceil_div", [x, y]) => self.meter.arithmetic(
                    constant::Arithmetic::from_token(name).unwrap(),
                    self.natural(x)?,
                    self.natural(y)?,
                    at,
                ),
                ("as_sint" | "as_uint", [_]) => Err(Error::new(at, "E_CONST",
                    format!("{name} converts a typed hardware word; use a representable integer constant here"))),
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

    fn negative_magnitude(&self, raw: &str, at: Span) -> Result<BigUint> {
        self.meter.step(at)?;
        let n = constant::literal(&raw[1..], at)?;
        self.meter.value(&n, at)?;
        Ok(n)
    }

    pub(super) fn constant_bits(&self, e: &Expr, ty: Type) -> Result<BigUint> {
        match &e.kind {
            ExprKind::Number(raw) if raw.starts_with('-') => {
                encode(self.negative_magnitude(raw, e.at)?, true, ty, e.at)
            }
            _ => encode(self.natural(e)?, false, ty, e.at),
        }
    }

    pub(super) fn fit(&mut self, v: Value, ty: Type, at: Span) -> Result<Id> {
        match v {
            #[cfg(feature = "named-data")]
            Value::Packed(_, layout) => Err(super::data::need_pack(at, &layout)),
            Value::Natural(n, loc) => Ok(self.node(loc, ty, Op::Const(encode(n, false, ty, loc)?))),
            Value::Negative(n, loc) => Ok(self.node(loc, ty, Op::Const(encode(n, true, ty, loc)?))),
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
                } else if cfg!(feature = "static-generate")
                    && matches!(op, "==" | "!=" | "<" | "<=" | ">" | ">=")
                    && matches!((&a, &b), (Value::Natural(..), Value::Natural(..)))
                {
                    "For a compile-time comparison use static if in the module with a let in each branch. \
                     Give one operand a hardware type for a runtime comparison"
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
        // Calls can recursively elaborate their arguments. Keep that path
        // out of the larger operator and builtin dispatch stack frames.
        let value = match &e.kind {
            ExprKind::Call(name, args) if !self.constant_call(name) => {
                self.call(name, args, e.at)?
            }
            _ => self.expression(e, hint)?,
        };
        #[cfg(all(feature = "pure-functions", feature = "named-data"))]
        if let Value::Packed(id, layout) = &value {
            self.functions.record_type(*id, layout);
        }
        Ok(value)
    }

    fn expression(&mut self, e: &Expr, hint: Option<Type>) -> Result<Value> {
        let at = e.at;
        let id = match &e.kind {
            ExprKind::Number(raw) if raw.starts_with('-') => {
                return Ok(Value::Negative(self.negative_magnitude(raw, at)?, at));
            }
            #[cfg(feature = "named-data")]
            ExprKind::WordArgument(_) => {
                return Err(Error::new(at, "E_TYPE", "a type is not a signal"))
            }
            ExprKind::Number(_) | ExprKind::PackedWidth(_) => {
                return Ok(Value::Natural(self.natural(e)?, at))
            }
            ExprKind::Ref(name) => {
                if self.design.bool_parameters.contains_key(name) {
                    return Err(Error::new(at, "E_TYPE", format!("compile-time bool {name} is not hardware data; select hardware with a static if")));
                }
                if let Some(n) = self.constants.get(name) {
                    return Ok(Value::Natural(n.clone(), at));
                }
                if self.lists.contains_key(name) {
                    return Err(lists::need_scalar(name, at));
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
                let word = matches!(a, Value::Hardware(_));
                let id = self.fit(a, Type::Bit, at).map_err(|mut e| {
                    if word {
                        e.message.push_str(syntax::inversion_hint());
                    }
                    e
                })?;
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
                    let id = self.node(at, layout.carrier(), Op::Mux(cond, y, n));
                    return Ok(Value::Packed(id, layout));
                }
                let (yes, no, ty) = self.pair(yes, no, hint, "?", at)?;
                self.node(at, ty, Op::Mux(cond, yes, no))
            }
            #[cfg(all(feature = "pure-functions", feature = "named-data"))]
            ExprKind::GenericCall(call) => {
                return self.invoke(&call.name, &call.types, &call.args, at)
            }
            ExprKind::Call(..) => return Ok(Value::Natural(self.natural(e)?, at)),
            ExprKind::Binary(op, _, _) if natural_operator(op) => {
                let n = self.natural(e).map_err(|mut error| {
                    if error.code == "E_CONST" && matches!(op.as_str(), "+" | "-") {
                        error.message.push_str(&format!(
                            "; {op} is compile-time arithmetic. For wrapping word arithmetic use {op}%"
                        ));
                    }
                    error
                })?;
                return Ok(Value::Natural(n, at));
            }
            ExprKind::Binary(op, a, b) => {
                let lhs = self.expr(a, None)?;
                let rhs = self.expr(b, None)?;
                return self.binary(at, op, lhs, rhs);
            }
        };
        Ok(Value::Hardware(id))
    }

    pub(super) fn binary(&mut self, at: Span, op: &str, lhs: Value, rhs: Value) -> Result<Value> {
        #[cfg(feature = "named-data")]
        if let Some((a, b, layout)) = super::data::common(&lhs, &rhs, at)? {
            let operation = match op {
                "==" => Bin::Eq,
                "!=" => Bin::Ne,
                #[cfg(feature = "pure-functions")]
                _ => return self.numeric_binary(at, op, a, b, layout),
                #[cfg(not(feature = "pure-functions"))]
                _ => return Err(super::data::need_pack(at, &layout)),
            };
            return Ok(Value::Hardware(self.node(
                at,
                Type::Bit,
                Op::Binary(operation, a, b),
            )));
        }
        let (a, b, ty) = self.pair(lhs, rhs, None, op, at)?;
        let (kind, result) = match op {
            "+%" | "+&" | "-%" if ty == Type::Bit => {
                return Err(Error::new(
                    at,
                    "E_TYPE",
                    "arithmetic requires uint or sint operands",
                ))
            }
            "+%" => (Bin::AddWrap, ty),
            "-%" => (Bin::SubWrap, ty),
            "+&" if matches!(ty, Type::Sint(_)) => {
                let width = ty.width();
                let wide = signed_width(width, 1, at)?;
                // Both extensions use a shared wire for sign and data,
                // preventing exponential RTL in chains of wide additions.
                let mut extend = |id: Id| -> Result<Id> {
                    let value = self.word_wire("signed_add", id, self.design.nodes[id].at)?;
                    let sign = self.node(
                        at,
                        Type::Bit,
                        Op::Slice {
                            value,
                            low: width - 1,
                        },
                    );
                    Ok(self.node(at, wide, Op::Binary(Bin::Cat, sign, value)))
                };
                let a = extend(a)?;
                let b = extend(b)?;
                return Ok(Value::Hardware(self.node(
                    at,
                    wide,
                    Op::Binary(Bin::AddWrap, a, b),
                )));
            }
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
        if let Type::Sint(width) = ty {
            if matches!(kind, Bin::Lt | Bin::Le | Bin::Gt | Bin::Ge) {
                return self
                    .signed_order(at, kind, a, b, width)
                    .map(Value::Hardware);
            }
        }

        Ok(Value::Hardware(self.node(
            at,
            result,
            Op::Binary(kind, a, b),
        )))
    }

    fn signed_order(&mut self, at: Span, op: Bin, a: Id, b: Id, width: usize) -> Result<Id> {
        // Keep 0 < x and x > 0 on the same path for both area and unknown bits.
        let zero = |i: Id| matches!(&self.design.nodes[i].op, Op::Const(n) if n.is_zero());
        let (a, b, op) = if zero(a) {
            let swapped = match op {
                Bin::Lt => Bin::Gt,
                Bin::Le => Bin::Ge,
                Bin::Gt => Bin::Lt,
                Bin::Ge => Bin::Le,
                _ => unreachable!(),
            };
            (b, a, swapped)
        } else {
            (a, b, op)
        };
        if zero(b) {
            let value = self.word_wire("signed_order", a, self.design.nodes[a].at)?;
            let sign = self.node(
                at,
                Type::Bit,
                Op::Slice {
                    value,
                    low: width - 1,
                },
            );
            return Ok(match op {
                Bin::Lt => sign,
                Bin::Ge => self.node(at, Type::Bit, Op::Not(sign)),
                Bin::Gt => {
                    let positive_sign = self.node(at, Type::Bit, Op::Not(sign));
                    let nonzero = self.node(at, Type::Bit, Op::Binary(Bin::Ne, value, b));
                    self.node(at, Type::Bit, Op::Binary(Bin::And, positive_sign, nonzero))
                }
                Bin::Le => {
                    let zero = self.node(at, Type::Bit, Op::Binary(Bin::Eq, value, b));
                    self.node(at, Type::Bit, Op::Binary(Bin::Or, sign, zero))
                }
                _ => unreachable!(),
            });
        }
        // Flipping the high bit maps signed order to unsigned order at
        // the same width, including the most negative representable value.
        let bits = Type::Uint(width);
        let mask = self.node(at, bits, Op::Const(BigUint::from(1u8) << (width - 1)));
        let a = self.node(at, bits, Op::Binary(Bin::Xor, a, mask));
        let b = self.node(at, bits, Op::Binary(Bin::Xor, b, mask));
        Ok(self.node(at, Type::Bit, Op::Binary(op, a, b)))
    }

    fn call(&mut self, name: &str, args: &[Expr], at: Span) -> Result<Value> {
        #[cfg(feature = "named-data")]
        if let Some(layout) = self.types.get(name).cloned() {
            return self.construct(&layout, args, at);
        }
        match (name, args) {
            #[cfg(feature = "pure-functions")]
            _ if self.functions.contains(name) => self.invoke(name, &[], args, at),
            #[cfg(all(
                feature = "full-product",
                feature = "named-data",
                feature = "pure-functions"
            ))]
            ("mul", [a, b]) => self.numeric_product(a, b, at),
            #[cfg(all(
                feature = "static-generate",
                feature = "named-data",
                feature = "pure-functions"
            ))]
            ("array_map", [target, source, function]) => {
                self.array_apply(Some(target), source, function, at)
            }
            #[cfg(all(
                feature = "static-generate",
                feature = "named-data",
                feature = "pure-functions"
            ))]
            ("array_reduce", [source, function]) => self.array_apply(None, source, function, at),
            _ => self.builtin(name, args, at),
        }
    }

    fn builtin(&mut self, name: &str, args: &[Expr], at: Span) -> Result<Value> {
        let id = match (name, args) {
            #[cfg(feature = "named-data")]
            ("pack" | "enum_valid", [x]) => self.pack_data(x, at, name == "enum_valid")?,
            #[cfg(feature = "word-ops")]
            ("shl" | "shr" | "sar" | "repeat", [x, k]) => self.word_call(name, x, k, at)?,
            #[cfg(feature = "full-product")]
            ("umul" | "smul", [x, y]) => {
                let mut operand = |v: &Expr| -> Result<(Id, usize, bool)> {
                    let id = self.expr(v, None)?.node(v.at)?;
                    match self.design.nodes[id].ty {
                        Type::Uint(w) => Ok((id, w, false)),
                        Type::Sint(w) if name == "smul" => Ok((id, w, true)),
                        _ if name == "smul" => Err(Error::new(
                            v.at,
                            "E_TYPE",
                            "smul needs two sint or two uint operands; bit is not a word",
                        )),
                        _ => Err(Error::new(v.at, "E_TYPE", "product operands must be uint")),
                    }
                };
                let (a, aw, sa) = operand(x)?;
                let (b, bw, sb) = operand(y)?;
                if sa != sb {
                    return Err(Error::new(
                        y.at,
                        "E_TYPE",
                        "smul needs two sint or two uint operands; convert explicitly",
                    ));
                }
                let op = if name == "smul" { Bin::SMul } else { Bin::UMul };
                let out = if sa {
                    signed_width(aw, bw, at)?
                } else {
                    widen(aw, bw, at)?
                };
                self.node(at, out, Op::Binary(op, a, b))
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
                        if name == "bit_at" {
                            format!("invalid bit index {hi} for {width} bits; expected 0 <= index < {width}")
                        } else {
                            format!("invalid slice [{hi}:{lo}] of {width} bits; use slice(word, high, low) with inclusive indices, 0 <= low <= high < {width}")
                        },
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
            #[cfg(feature = "named-data")]
            ("unpack", [target, raw]) => return self.unpack_record(target, raw),
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            (syntax::ARRAY_READ, [source, indices @ ..]) => {
                return self.array_access(source, indices, false, at);
            }
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            ("in_bounds", [source, indices @ ..]) => {
                return self.array_access(source, indices, true, at);
            }
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            ("array_collect", [target, family]) => return self.array_collect(target, family, at),
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            ("array_of", [target, values @ ..]) => return self.array_of(target, values, at),
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            ("array_set", [source, indices @ .., value]) => {
                return self.array_set(source, indices, value, at);
            }
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            ("array_slice" | "array_permute", [target, source, axes @ ..]) => {
                return self.array_rewire(target, source, axes, name == "array_permute", at);
            }
            ("as_sint" | "as_uint", [x]) => {
                let value = self.expr(x, None)?.node(x.at)?;
                let out = match (name, self.design.nodes[value].ty) {
                    ("as_sint", Type::Uint(w)) => signed_width(w, 0, at)?,
                    ("as_uint", Type::Sint(w)) => Type::Uint(w),
                    _ => {
                        return Err(Error::new(
                            x.at,
                            "E_TYPE",
                            format!("{name} requires the opposite signedness"),
                        ))
                    }
                };
                self.node(at, out, Op::Slice { value, low: 0 })
            }
            ("concat", [_, _]) => {
                let mut error = invalid_call(at, name, args);
                error
                    .message
                    .push_str("; use cat(high, low) to join two hardware words");
                return Err(error);
            }
            ("mux", [_, _, _]) => {
                let mut error = invalid_call(at, name, args);
                error
                    .message
                    .push_str("; for a bit selector use sel ? a : b; see xumi explain mux");
                return Err(error);
            }
            _ => return Err(invalid_call(at, name, args)),
        };
        Ok(Value::Hardware(id))
    }
}

fn encode(n: BigUint, negative: bool, ty: Type, at: Span) -> Result<BigUint> {
    let w = ty.width();
    let sign = matches!(ty, Type::Sint(_));
    if negative {
        if !sign {
            return Err(Error::new(at, "E_TYPE", "a negative literal requires sint"));
        }
        if n.is_zero() {
            return Ok(n);
        }
        let limit = BigUint::from(1u8) << (w - 1);
        if n > limit {
            return Err(Error::new(
                at,
                "E_RANGE",
                format!("-{n} does not fit {ty:?}"),
            ));
        }
        return Ok((limit << 1) - n);
    }
    if n.bits() > (w - usize::from(sign)) as u64 {
        return Err(Error::new(
            at,
            "E_RANGE",
            format!("{n} does not fit {ty:?}"),
        ));
    }
    Ok(n)
}

pub(super) fn signed_width(a: usize, b: usize, at: Span) -> Result<Type> {
    a.checked_add(b)
        .filter(|w| *w <= 1 << 20)
        .map(Type::Sint)
        .ok_or_else(|| Error::new(at, "E_LIMIT", "sint exceeds 1048576 bits"))
}

pub(super) fn natural_operator(op: &str) -> bool {
    matches!(op, "+" | "-" | "*" | "/")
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
