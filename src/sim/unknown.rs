//! Track uninitialized bits alongside the ordinary two-state evaluator.
//! A masked bit's numeric value is arbitrary. Never let that value influence
//! a bit marked known. This does not add X or Z to the stimulus alphabet.
use super::{with_bank, word::State, Bank, Bin, Circuit, Design, Id, Op, Word};
use std::ops::{BitAnd, BitOr, BitXor, Shl};

impl Circuit<'_> {
    pub(super) fn settle_tracked(&mut self) {
        self.settle();
        with_bank!(&mut self.bank, state => state.track(self.design, &self.references));
    }
}

impl<T: Word> State<T> {
    pub(super) fn init_unknown(&mut self) {
        self.unknown = vec![T::zero(); self.values.len()];
    }

    pub(super) fn uninitialized(&mut self, slot: Id, width: usize) {
        self.unknown[slot] = T::mask(width);
    }

    pub(super) fn add_stage(&mut self) -> Id {
        let meta = self.values.len();
        self.values.push(T::zero());
        self.unknown.push(T::one());
        meta
    }

    fn track(&mut self, design: &Design, references: &[Id])
    where
        for<'b> &'b T:
            BitAnd<Output = T> + BitOr<Output = T> + BitXor<Output = T> + Shl<usize, Output = T>,
        T: BitOr<Output = T>,
        for<'b> T: BitOr<&'b T, Output = T>,
    {
        let nodes = &design.nodes;
        let v = &self.values;
        let x = &mut self.unknown;
        for (id, node) in nodes.iter().enumerate() {
            let width = node.ty.width();
            x[id] = match node.op {
                Op::Const(_) => continue,
                Op::Ref(_) => x[references[id]].clone(),
                Op::Not(a) => x[a].clone(),
                Op::Slice { value, low } => x[value].slice(low, width),
                Op::Mux(c, a, b) if x[c].is_zero() => x[if v[c].is_zero() { b } else { a }].clone(),
                Op::Mux(_, a, b) => &x[a] | &x[b] | (&v[a] ^ &v[b]),
                Op::Binary(_, a, b) if x[a].is_zero() && x[b].is_zero() => T::zero(),
                Op::Binary(kind, a, b) => match kind {
                    Bin::Cat => (&x[a] << nodes[b].ty.width()) | &x[b],
                    Bin::And => (&x[a] & &x[b]) | (&x[a] & &v[b]) | (&x[b] & &v[a]),
                    Bin::Or => {
                        let ones = T::mask(width);
                        let not_a = &ones ^ &v[a];
                        let not_b = &ones ^ &v[b];
                        (&x[a] & &x[b]) | (&x[a] & &not_b) | (&x[b] & &not_a)
                    }
                    Bin::Xor => &x[a] | &x[b],
                    Bin::Eq | Bin::Ne => {
                        let diff = &v[a] ^ &v[b];
                        // One definitely unequal bit is enough to decide equality.
                        let uncertain = &x[a] | &x[b];
                        ((&diff & &uncertain) == diff).into()
                    }
                    _ => T::mask(width),
                },
            };
        }
    }
}
