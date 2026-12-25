//! Track uninitialized bits alongside the ordinary two-state evaluator.
//! A masked bit's numeric value is arbitrary. Never let that value influence
//! a bit marked known. This does not add X or Z to the stimulus alphabet.
use super::{plan::Instruction, with_bank, word::State, Bank, Bin, Circuit, Id, Word};
use std::ops::{BitAnd, BitOr, BitXor, Shl};

impl Circuit<'_> {
    pub(super) fn settle_tracked(&mut self) {
        self.settle();
        with_bank!(&mut self.bank, state => state.track(&self.program.code));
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

    fn track(&mut self, code: &[Instruction])
    where
        for<'b> &'b T:
            BitAnd<Output = T> + BitOr<Output = T> + BitXor<Output = T> + Shl<usize, Output = T>,
        T: BitOr<Output = T>,
        for<'b> T: BitOr<&'b T, Output = T>,
    {
        let v = &self.values;
        let x = &mut self.unknown;
        for (id, &op) in code.iter().enumerate() {
            x[id] = match op {
                Instruction::Copy(a) => x[a].clone(),
                Instruction::Not(a) => x[a].clone(),
                Instruction::Slice(value, low, width) => x[value].slice(low, width),
                Instruction::Mux(c, a, b) if x[c].is_zero() => {
                    x[if v[c].is_zero() { b } else { a }].clone()
                }
                Instruction::Mux(_, a, b) => &x[a] | &x[b] | (&v[a] ^ &v[b]),
                Instruction::Binary(_, a, b, _) if x[a].is_zero() && x[b].is_zero() => T::zero(),
                Instruction::Binary(kind, a, b, width) => match kind {
                    Bin::Cat => (&x[a] << width) | &x[b],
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
