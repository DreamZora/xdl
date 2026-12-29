//! A fixed array is a checked layout on a packed word, not a memory.
//! Resolve constant axes to slices. For a signal index, select an entire
//! subarray at each axis; never flatten an out-of-range column into the next row.
use super::expr::Value;
use super::*;
use crate::ir::{Bin, LayoutBody};
use crate::syntax::ExprKind;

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
                value = match index {
                    Index::Known(k) => self.node(
                        at,
                        ty,
                        Op::Slice {
                            value,
                            low: k * stride,
                        },
                    ),
                    Index::Wire { id, bits } => self.pick(value, ty, count, id, bits, pos)?,
                };
            }
        }
        if valid {
            return Ok(bounds.unwrap_or_else(|| self.node(at, Type::Bit, Op::Const(1u8.into()))));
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
        // Consume the index MSB first. Each split drops half of the remaining
        // candidates. Only the last incomplete block needs a zero suffix.
        for bit in (0..used.min(bits)).rev() {
            let half = stride << bit;
            let ty = Type::Uint(half);
            value = self.word_wire("array", value, at)?;
            let low = self.node(at, ty, Op::Slice { value, low: 0 });
            let n = half.min(self.design.nodes[value].ty.width() - half);
            let mut high = self.node(at, Type::Uint(n), Op::Slice { value, low: half });
            if n < half {
                let pad = self.node(at, Type::Uint(half - n), Op::Const(BigUint::ZERO));
                high = self.node(at, ty, Op::Binary(Bin::Cat, pad, high));
            }
            let b = self.node(
                at,
                Type::Bit,
                Op::Slice {
                    value: index,
                    low: bit,
                },
            );
            value = self.node(at, ty, Op::Mux(b, high, low));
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

    pub(super) fn is_array(&self, source: &Expr) -> bool {
        matches!(&source.kind, ExprKind::Ref(name)
            if self.design.layouts.get(name).is_some_and(|l| matches!(l.body,LayoutBody::Array{..})))
    }
}
