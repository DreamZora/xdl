//! A fixed array is a checked layout on a packed word, not a memory.
//! Resolve constant axes to slices. For a signal index, select an entire
//! subarray at each axis; never flatten an out-of-range column into the next row.
use super::expr::Value;
use super::*;
use crate::ir::{Bin, LayoutBody};

enum Index {
    Known(usize),
    Wire { id: Id, bits: usize },
}

impl Builder {
    pub(super) fn array_access(
        &mut self,
        source: &Expr,
        indices: &[Expr],
        valid: bool,
        at: Span,
    ) -> Result<Id> {
        let expected = || Error::new(source.at, "E_TYPE", "expected an array");
        let Value::Packed(mut value, layout) = self.expr(source, None)? else {
            return Err(expected());
        };
        if self.payload(&layout) {
            return Err(Error::new(
                source.at,
                "E_TYPE",
                "a generic payload has no visible axes; index it in the caller",
            ));
        }
        let LayoutBody::Array { shape, element } = &layout.body else {
            return Err(expected());
        };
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
        let mut stride = layout.width;
        let mut bounds = None;
        let mut start = 0;
        for (i, (&count, arg)) in shape.iter().zip(indices).enumerate() {
            stride /= count;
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
            let ty = if i + 1 == shape.len() {
                *element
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
            return Ok(bounds.unwrap_or_else(|| self.node(at, Type::Bit, Op::Const(1u8.into()))));
        }
        if self.design.nodes[value].ty != *element {
            value = self.node(at, *element, Op::Slice { value, low: start });
        }
        Ok(value)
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
