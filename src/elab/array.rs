//! A fixed array is a checked layout on a packed word, not a memory.
//! Resolve constant axes to slices. For a signal index, select an entire
//! subarray at each axis; never flatten an out-of-range column into the next row.
use super::expr::Value;
use super::*;
use crate::ir::{Bin, Layout, LayoutBody, SharedLayout};
use crate::syntax::ExprKind;

pub(super) mod combine;
mod transform;

struct Array<'a> {
    shape: &'a [usize],
    element: Type,
    nested: Option<&'a SharedLayout>,
}

impl Array<'_> {
    fn check_count(&self, values: &[Expr], at: Span) -> Result<()> {
        let count = self.shape.iter().product::<usize>();
        if values.len() != count {
            return Err(Error::new(
                at,
                "E_TYPE",
                format!(
                    "shape {:?} requires {count} elements, got {}",
                    self.shape,
                    values.len()
                ),
            ));
        }
        Ok(())
    }

    fn operand(&self, builder: &mut Builder, e: &Expr) -> Result<Id> {
        match self.nested {
            Some(inner) => builder.packed_operand(e, inner),
            None => builder.operand(e, self.element),
        }
    }
}

enum Index {
    Known(usize),
    Wire { id: Id, bits: usize },
}

impl Builder {
    // A single operation may fan out to many coordinates. Bound expansion
    // across a whole specialization, including unrolled calls and functions.
    pub(super) fn charge_array(&mut self, count: usize, at: Span) -> Result<()> {
        self.array_pieces += count;
        if self.array_pieces > 65_536 {
            return Err(Error::new(
                at,
                "E_LIMIT",
                "array expansion exceeds 65536 pieces",
            ));
        }
        Ok(())
    }

    pub(super) fn array_source(&mut self, source: &Expr) -> Result<(Id, SharedLayout)> {
        match self.expr(source, None)? {
            Value::Packed(value, layout) => Ok((value, layout)),
            _ => Err(Error::new(source.at, "E_TYPE", "expected an array")),
        }
    }

    pub(super) fn array_target(&self, target: &Expr) -> Result<SharedLayout> {
        let ExprKind::Ref(name) = &target.kind else {
            return Err(Error::new(
                target.at,
                "E_TYPE",
                "expected an array type name",
            ));
        };
        self.layout(&Name {
            text: name.clone(),
            at: target.at,
        })
    }

    fn array<'a>(&self, layout: &'a Layout, at: Span) -> Result<Array<'a>> {
        if self.payload(layout) {
            return Err(Error::new(
                at,
                "E_TYPE",
                "a generic payload has no visible axes; index it in the caller",
            ));
        }
        let LayoutBody::Array {
            shape,
            element,
            nested,
        } = &layout.body
        else {
            return Err(Error::new(
                at,
                "E_TYPE",
                format!("{} is not an array", layout.name),
            ));
        };
        Ok(Array {
            shape,
            element: *element,
            nested: nested.as_ref(),
        })
    }

    pub(super) fn array_of(&mut self, target: &Expr, values: &[Expr], at: Span) -> Result<Value> {
        let layout = self.array_target(target)?;
        let array = self.array(&layout, target.at)?;
        array.check_count(values, at)?;
        self.charge_array(values.len(), at)?;
        let mut pieces = Vec::with_capacity(values.len());
        for item in values {
            pieces.push(array.operand(self, item)?);
        }
        pieces.reverse();
        Ok(Value::Packed(self.concatenate(pieces, at), layout))
    }

    // Collect the visible indexed lets by coordinate, not lexical order
    // ("10" before "2") or the order in which the bindings were generated.
    pub(super) fn array_collect(
        &mut self,
        target: &Expr,
        family: &Expr,
        at: Span,
    ) -> Result<Value> {
        use std::fmt::Write;
        let layout = self.array_target(target)?;
        let array = self.array(&layout, target.at)?;
        let ExprKind::Ref(base) = &family.kind else {
            return Err(Error::new(
                family.at,
                "E_TYPE",
                "expected a generated let family",
            ));
        };
        if base.contains('.') || self.names.contains_key(base) {
            return Err(Error::new(
                family.at,
                "E_NAME",
                format!("expected a generated let family, got {base}"),
            ));
        }
        let count = array.shape.iter().product();
        self.charge_array(count, at)?;
        let prefix = format!("{base}$gen$");
        let mut pieces = Vec::with_capacity(count);
        for index in 0..count {
            let mut name = format!("{base}$gen");
            let mut stride = count;
            for &extent in array.shape {
                stride /= extent;
                write!(&mut name, "${}", index / stride % extent).unwrap();
            }
            let coordinate = || format!("{base}[{}]", name[prefix.len()..].replace('$', "]["));
            let Some(&slot) = self.index.get(&name) else {
                return Err(Error::new(
                    family.at,
                    "E_NAME",
                    format!("{} requires generated let {}", layout.name, coordinate()),
                ));
            };
            let decl = self.design.signals[slot].at;
            let element = Expr {
                at: family.at,
                kind: ExprKind::Ref(name.clone()),
            };
            let item = array.operand(self, &element).map_err(|mut e| {
                e.message.push_str(&format!(" at {}", coordinate()));
                e.related(&self.design.source, decl)
            })?;
            pieces.push(item);
        }
        // Do not silently drop a surplus coordinate. Indexed instances
        // contribute dotted pins, not let declarations.
        let actual = self
            .index
            .range(prefix.clone()..)
            .take_while(|(key, _)| key.starts_with(&prefix))
            .filter(|(key, _)| !key.contains('.'))
            .count();
        if actual != count {
            return Err(Error::new(
                family.at,
                "E_TYPE",
                format!(
                    "{} requires {count} elements, {base} has {actual}",
                    layout.name
                ),
            ));
        }
        pieces.reverse();
        Ok(Value::Packed(self.concatenate(pieces, at), layout))
    }

    pub(super) fn array_init(&self, expected: &Layout, args: &[Expr], at: Span) -> Result<BigUint> {
        let (target, values) = args.split_first().unwrap();
        let layout = self.array_target(target)?;
        let array = self.array(&layout, target.at)?;
        if layout.as_ref() != expected {
            return Err(Error::new(
                target.at,
                "E_TYPE",
                format!("expected {}, got {}", expected.name, layout.name),
            ));
        }
        array.check_count(values, at)?;
        let mut bits = BigUint::ZERO;
        for (i, arg) in values.iter().enumerate() {
            let value = match array.nested {
                Some(inner) => self.packed_init(arg, inner)?,
                None => self.constant_bits(arg, array.element)?,
            };
            bits |= value << (i * array.element.width());
        }
        Ok(bits)
    }

    fn check_axes(
        &self,
        layout: &Layout,
        shape: &[usize],
        indices: &[Expr],
        at: Span,
    ) -> Result<()> {
        if shape.len() != indices.len() {
            return Err(Error::new(
                at,
                "E_TYPE",
                format!(
                    "{} requires {} indices, got {}",
                    layout.name,
                    shape.len(),
                    indices.len()
                ),
            ));
        }
        Ok(())
    }

    fn array_index(
        &mut self,
        layout: &Layout,
        i: usize,
        count: usize,
        arg: &Expr,
    ) -> Result<Index> {
        let pos = arg.at;
        let outside = || {
            Error::new(
                pos,
                "E_RANGE",
                format!("{} axis {i} requires an index in 0..{count}", layout.name),
            )
        };
        let index = match self.expr(arg, None)? {
            Value::Natural(n, _) => {
                Index::Known(n.to_usize().filter(|&k| k < count).ok_or_else(outside)?)
            }
            Value::Negative(..) => return Err(outside()),
            v => {
                let id = v.node(pos)?;
                let Type::Uint(bits) = self.design.nodes[id].ty else {
                    return Err(Error::new(
                        pos,
                        "E_TYPE",
                        "expected an unsigned array index",
                    ));
                };
                Index::Wire {
                    id: self.word_wire("index", id, pos)?,
                    bits,
                }
            }
        };
        Ok(index)
    }

    pub(super) fn array_access(
        &mut self,
        source: &Expr,
        indices: &[Expr],
        valid: bool,
        at: Span,
    ) -> Result<Value> {
        let (mut value, layout) = self.array_source(source)?;
        let Array {
            shape,
            element,
            nested,
        } = self.array(&layout, source.at)?;
        self.check_axes(&layout, shape, indices, at)?;
        let mut stride = layout.width;
        let mut bounds = None;
        let mut start = 0;
        for (i, (&count, arg)) in shape.iter().zip(indices).enumerate() {
            stride /= count;
            let pos = arg.at;
            let index = self.array_index(&layout, i, count, arg)?;
            let ty = if i + 1 == shape.len() {
                element
            } else {
                Type::Uint(stride)
            };
            if valid {
                if let Index::Wire { id, bits } = index {
                    let inside = self.within(id, bits, count, pos);
                    bounds = Some(match bounds {
                        None => inside,
                        Some(prev) => self.node(pos, Type::Bit, Op::Binary(Bin::And, prev, inside)),
                    });
                }
            } else {
                match index {
                    // Consecutive static axes are a single contiguous subword.
                    Index::Known(k) => start += k * stride,
                    Index::Wire { id, bits } => {
                        let row = Type::Uint(count * stride);
                        if self.design.nodes[value].ty != row {
                            value = self.node(at, row, Op::Slice { value, low: start });
                        }
                        value = self.pick(value, ty, count, id, bits, pos)?;
                        start = 0;
                    }
                }
            }
        }
        if valid {
            return Ok(Value::Hardware(bounds.unwrap_or_else(|| {
                self.node(at, Type::Bit, Op::Const(1u8.into()))
            })));
        }
        if self.design.nodes[value].ty != element {
            value = self.node(at, element, Op::Slice { value, low: start });
        }
        Ok(match nested {
            Some(inner) => Value::Packed(value, inner.clone()),
            None => Value::Hardware(value),
        })
    }

    // Bits above the address field denote invalid codes even on singleton axes.
    // Collapse them with an equality test rather than building one stage per bit.
    fn high_index(&mut self, index: Id, bits: usize, used: usize, at: Span) -> Option<Id> {
        if bits <= used {
            return None;
        }
        let ty = Type::Uint(bits - used);
        let high = self.node(
            at,
            ty,
            Op::Slice {
                value: index,
                low: used,
            },
        );
        let zero = self.node(at, ty, Op::Const(BigUint::ZERO));
        Some(self.node(at, Type::Bit, Op::Binary(Bin::Ne, high, zero)))
    }

    fn within(&mut self, index: Id, bits: usize, count: usize, at: Span) -> Id {
        let last = count - 1;
        let used = (usize::BITS - last.leading_zeros()) as usize;
        if bits < used {
            return self.node(at, Type::Bit, Op::Const(1u8.into()));
        }
        // Compare against the last valid code, low bits first. A known higher
        // bit can decide the result even if the low suffix is unknown.
        let mut outside = self.node(at, Type::Bit, Op::Const(BigUint::ZERO));
        for bit in 0..used {
            let b = self.node(
                at,
                Type::Bit,
                Op::Slice {
                    value: index,
                    low: bit,
                },
            );
            let op = if (last >> bit) & 1 == 1 {
                Bin::And
            } else {
                Bin::Or
            };
            outside = self.node(at, Type::Bit, Op::Binary(op, b, outside));
        }
        if let Some(high) = self.high_index(index, bits, used, at) {
            outside = self.node(at, Type::Bit, Op::Binary(Bin::Or, high, outside));
        }
        self.node(at, Type::Bit, Op::Not(outside))
    }

    fn pick(
        &mut self,
        mut value: Id,
        element: Type,
        count: usize,
        index: Id,
        bits: usize,
        at: Span,
    ) -> Result<Id> {
        let used = (usize::BITS - (count - 1).leading_zeros()) as usize;
        let stride = element.width();
        // Advancing by a whole number of words preserves row boundaries.
        // Consume low bits first and pad invalid codes with zero. Keeping the
        // network logarithmic avoids enumerating all possible coordinates.
        let width = stride * count;
        for bit in 0..used.min(bits) {
            let skip = stride << bit;
            let ty = Type::Uint(width);
            value = self.word_wire("array", value, at)?;
            let kept = self.node(at, Type::Uint(width - skip), Op::Slice { value, low: skip });
            let zero = self.node(at, Type::Uint(skip), Op::Const(BigUint::ZERO));
            let shifted = self.node(at, ty, Op::Binary(Bin::Cat, zero, kept));
            let b = self.node(
                at,
                Type::Bit,
                Op::Slice {
                    value: index,
                    low: bit,
                },
            );
            value = self.node(at, ty, Op::Mux(b, shifted, value));
        }
        if self.design.nodes[value].ty != element {
            value = self.node(at, element, Op::Slice { value, low: 0 });
        }
        if let Some(high) = self.high_index(index, bits, used, at) {
            let zero = self.node(at, element, Op::Const(BigUint::ZERO));
            value = self.node(at, element, Op::Mux(high, zero, value));
        }
        Ok(value)
    }

    // Generated bindings and array reads use the same bracket syntax.
    // Keep both namespaces available, but never allow one to shadow the other.
    pub(super) fn check_array_names(&self) -> Result<()> {
        for (name, layout) in &self.design.layouts {
            if !matches!(layout.body, LayoutBody::Array { .. }) {
                continue;
            }
            let prefix = format!("{name}$gen$");
            if let Some((actual, &at)) = self.names.range(prefix.clone()..).next() {
                if actual.starts_with(&prefix) {
                    return Err(Error::new(
                        at,
                        "E_DUP",
                        format!("generated binding shadows array {name}"),
                    ));
                }
            }
        }
        Ok(())
    }
}
