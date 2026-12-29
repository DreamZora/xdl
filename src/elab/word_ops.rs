//! Fixed-width wiring and variable-distance selection in the existing IR.
use super::expr::Value;
use super::*;
use crate::ir::Bin;

impl Builder {
    pub(super) fn word_call(&mut self, name: &str, x: &Expr, k: &Expr, at: Span) -> Result<Id> {
        let value = self.expr(x, None)?.node(x.at)?;
        let ty = self.design.nodes[value].ty;
        if let Type::Sint(width) = ty {
            if name == "shr" {
                return Err(Error::new(
                    x.at,
                    "E_TYPE",
                    "use sar for sint or explicitly convert to uint",
                ));
            }
            let raw = self.node(at, Type::Uint(width), Op::Slice { value, low: 0 });
            let bits = self.word_bits(name, raw, x.at, k, at)?;
            if name == "repeat" {
                return Ok(bits);
            }
            return Ok(self.node(
                at,
                ty,
                Op::Slice {
                    value: bits,
                    low: 0,
                },
            ));
        }
        self.word_bits(name, value, x.at, k, at)
    }

    fn word_bits(
        &mut self,
        name: &str,
        value: Id,
        operand: Span,
        k: &Expr,
        at: Span,
    ) -> Result<Id> {
        let ty = self.design.nodes[value].ty;
        if name == "repeat" {
            let count = self
                .natural(k)?
                .to_usize()
                .filter(|&n| n > 0 && ty.width().checked_mul(n).is_some())
                .ok_or_else(|| {
                    Error::new(
                        k.at,
                        "E_RANGE",
                        "repeat needs a positive count and representable result width",
                    )
                })?;
            return self.copies(value, count, at);
        }
        let Type::Uint(width) = ty else {
            return Err(Error::new(operand, "E_TYPE", "shift data must be uint"));
        };
        let distance = self.expr(k, None)?;
        if matches!(distance, Value::Negative(..)) {
            return Err(Error::new(
                k.at,
                "E_TYPE",
                "shift distance must be a natural or uint",
            ));
        }
        if matches!(&distance, Value::Natural(n, _) if n.is_zero()) {
            return Ok(value);
        }
        let value = self.word_wire(name, value, at)?;
        // Reuse the original sign even if other bits are unknown.
        let fill = if name == "sar" {
            let sign = self.node(
                at,
                Type::Bit,
                Op::Slice {
                    value,
                    low: width - 1,
                },
            );
            let bits = self.copies(sign, width, at)?;
            self.word_wire("sign", bits, at)?
        } else {
            self.node(at, ty, Op::Const(BigUint::ZERO))
        };
        let left = name == "shl";
        let amount = match distance {
            Value::Natural(n, _) => {
                let shift = n.to_usize().unwrap_or(usize::MAX);
                return Ok(if shift >= width {
                    fill
                } else {
                    self.shift_stage(at, value, shift, fill, left)
                });
            }
            value => value.node(k.at)?,
        };
        let Type::Uint(bits) = self.design.nodes[amount].ty else {
            return Err(Error::new(
                k.at,
                "E_TYPE",
                "shift distance must be a natural or uint",
            ));
        };
        let amount = self.word_wire("distance", amount, at)?;
        let steps = ((usize::BITS - (width - 1).leading_zeros()) as usize).min(bits);
        let mut current = value;
        for i in 0..steps {
            let bit = self.node(
                at,
                Type::Bit,
                Op::Slice {
                    value: amount,
                    low: i,
                },
            );
            let prev = self.word_wire(name, current, at)?;
            let moved = self.shift_stage(at, prev, 1 << i, fill, left);
            current = self.node(at, ty, Op::Mux(bit, moved, prev));
        }
        if bits > steps {
            let high = Type::Uint(bits - steps);
            let extra = self.node(
                at,
                high,
                Op::Slice {
                    value: amount,
                    low: steps,
                },
            );
            let zero = self.node(at, high, Op::Const(BigUint::ZERO));
            let large = self.node(at, Type::Bit, Op::Binary(Bin::Ne, extra, zero));
            current = self.node(at, ty, Op::Mux(large, fill, current));
        }
        Ok(current)
    }
    // Every intermediate width is bounded by the checked result width.
    fn copies(&mut self, mut block: Id, mut count: usize, at: Span) -> Result<Id> {
        if count == 1 && self.design.nodes[block].ty == Type::Bit {
            return Ok(self.node(
                at,
                Type::Uint(1),
                Op::Slice {
                    value: block,
                    low: 0,
                },
            ));
        }
        let mut result = None;
        while count != 0 {
            if count > 1 {
                block = self.word_wire("repeat", block, at)?;
            }
            if count & 1 != 0 {
                result = Some(match result {
                    None => block,
                    Some(id) => self.join_words(at, block, id),
                });
            }
            count >>= 1;
            if count != 0 {
                block = self.join_words(at, block, block);
            }
        }
        Ok(result.expect("positive count"))
    }

    fn join_words(&mut self, at: Span, a: Id, b: Id) -> Id {
        let width = self.design.nodes[a].ty.width() + self.design.nodes[b].ty.width();
        self.node(at, Type::Uint(width), Op::Binary(Bin::Cat, a, b))
    }

    fn shift_stage(&mut self, at: Span, value: Id, shift: usize, fill: Id, left: bool) -> Id {
        let kept = self.design.nodes[value].ty.width() - shift;
        let data = self.node(
            at,
            Type::Uint(kept),
            Op::Slice {
                value,
                low: if left { 0 } else { shift },
            },
        );
        let pad = self.node(
            at,
            Type::Uint(shift),
            Op::Slice {
                value: fill,
                low: 0,
            },
        );
        if left {
            self.join_words(at, data, pad)
        } else {
            self.join_words(at, pad, data)
        }
    }
}
