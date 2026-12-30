//! The unknown plane is one where an input bit is not defined. Data bits
//! underneath it are arbitrary, including when the JIT folds expressions.
use super::{Builder, Instruction, Value};

impl Builder {
    pub(super) fn bit_op(&mut self, op: &str, a: &Value, b: &Value) -> Value {
        self.value(a.width, format_args!("{op} {a}, {}", b.name))
    }

    pub(super) fn any_bit(&mut self, value: &Value) -> Value {
        self.value(1, format_args!("icmp ne {value}, 0"))
    }

    pub(super) fn propagate(&mut self, op: Instruction, slots: &[Value], x: &[Value]) -> Value {
        use Instruction::*;
        match op {
            Read(..) => unreachable!("port masks are read from the bank"),
            Copy(a) | Not(a) => x[a].clone(),
            Slice(..) | Cat(..) => self.eval(op, x),
            Mux(c, a, b) => {
                let chosen = self.value(
                    x[a].width,
                    format_args!("select {}, {}, {}", slots[c], x[a], x[b]),
                );
                let diff = self.bit_op("xor", &slots[a], &slots[b]);
                let either = self.bit_op("or", &x[a], &x[b]);
                let merged = self.bit_op("or", &either, &diff);
                self.value(
                    chosen.width,
                    format_args!("select {}, {merged}, {chosen}", x[c]),
                )
            }
            And(a, b) | Or(a, b, _) => {
                // Either input can force the result to a known 0 (AND) or 1 (OR).
                let mut influence = |i: usize, j: usize| {
                    let other = if matches!(op, And(..)) {
                        slots[j].clone()
                    } else {
                        self.value(x[j].width, format_args!("xor {}, -1", slots[j]))
                    };
                    let possible = self.bit_op("or", &x[j], &other);
                    self.bit_op("and", &x[i], &possible)
                };
                let left = influence(a, b);
                let right = influence(b, a);
                self.bit_op("or", &left, &right)
            }
            Xor(a, b) => self.bit_op("or", &x[a], &x[b]),
            Eq(a, b) | Ne(a, b) => {
                let diff = self.bit_op("xor", &slots[a], &slots[b]);
                let either = self.bit_op("or", &x[a], &x[b]);
                let masked = self.bit_op("and", &diff, &either);
                let undecided = self.value(1, format_args!("icmp eq {masked}, {}", diff.name));
                let unknown = self.any_bit(&either);
                self.bit_op("and", &undecided, &unknown)
            }
            AddWrap(a, b, _)
            | SubWrap(a, b, _)
            | AddWide(a, b, _)
            | UMul(a, b, _)
            | SMul(a, b, ..)
            | Lt(a, b)
            | Le(a, b)
            | Gt(a, b)
            | Ge(a, b) => {
                let left = self.any_bit(&x[a]);
                let right = self.any_bit(&x[b]);
                let any = self.bit_op("or", &left, &right);
                let width = match op {
                    AddWrap(_, _, w) | SubWrap(_, _, w) | AddWide(_, _, w) | UMul(_, _, w) => w,
                    SMul(_, _, a, b) => (a + b) as usize,
                    _ => 1,
                };
                if width == 1 {
                    any
                } else {
                    self.value(width, format_args!("sext {any} to i{width}"))
                }
            }
        }
    }
}
