//! Track uninitialized bits alongside the ordinary two-state evaluator.
//! A masked bit's numeric value is arbitrary. Never let that value influence
//! a bit marked known. This does not add X or Z to the stimulus alphabet.
use super::{plan::Instruction, with_bank, word::State, Bank, Circuit, Id, Word};
use std::ops::{BitAnd, BitOr, BitXor, Shl};

impl Circuit<'_> {
    pub(super) fn settle_tracked(&mut self) {
        self.settle();
        #[cfg(feature = "llvm-orc")]
        if self.native.is_some() {
            // A compiled settle already computed both planes.
            return;
        }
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

    pub(super) fn add_stage(&mut self, width: usize) -> Id {
        let meta = self.values.len();
        self.values.push(T::zero());
        self.unknown.push(T::mask(width));
        meta
    }

    fn track(&mut self, code: &[Instruction])
    where
        for<'b> &'b T:
            BitAnd<Output = T> + BitOr<Output = T> + BitXor<Output = T> + Shl<usize, Output = T>,
        T: BitOr<Output = T>,
        for<'b> T: BitOr<&'b T, Output = T>,
    {
        let arithmetic = |a: &T, b: &T, width| {
            if a.is_zero() && b.is_zero() {
                T::zero()
            } else {
                T::mask(width)
            }
        };
        let v = &self.values;
        let x = &mut self.unknown;
        for (id, &op) in code.iter().enumerate() {
            x[id] = match op {
                Instruction::Copy(a) => x[a].clone(),
                Instruction::Read(index, addr) => {
                    let bank = &self.memories[index];
                    if addr.is_some_and(|a| !x[a].is_zero()) {
                        bank.full.clone()
                    } else {
                        let address = addr.map_or(0, |a| v[a].to_usize().unwrap_or(usize::MAX));
                        bank.observed(address)
                            .map_or_else(T::zero, |word| &bank.full ^ &word.known)
                    }
                }
                Instruction::Not(a) => x[a].clone(),
                Instruction::Slice(value, low, width) => x[value].slice(low, width),
                Instruction::Mux(c, a, b) if x[c].is_zero() => {
                    x[if v[c].is_zero() { b } else { a }].clone()
                }
                Instruction::Mux(_, a, b) => &x[a] | &x[b] | (&v[a] ^ &v[b]),
                // Avoid materializing wide masks for fully known operands.
                Instruction::And(a, b)
                | Instruction::Or(a, b, _)
                | Instruction::Eq(a, b)
                | Instruction::Ne(a, b)
                    if x[a].is_zero() && x[b].is_zero() =>
                {
                    T::zero()
                }
                Instruction::Cat(a, b, width) => (&x[a] << width) | &x[b],
                Instruction::And(a, b) => (&x[a] & &x[b]) | (&x[a] & &v[b]) | (&x[b] & &v[a]),
                Instruction::Or(a, b, width) => {
                    let ones = T::mask(width);
                    let not_a = &ones ^ &v[a];
                    let not_b = &ones ^ &v[b];
                    (&x[a] & &x[b]) | (&x[a] & &not_b) | (&x[b] & &not_a)
                }
                Instruction::Xor(a, b) => &x[a] | &x[b],
                Instruction::Eq(a, b) | Instruction::Ne(a, b) => {
                    let diff = &v[a] ^ &v[b];
                    // One definitely unequal bit is enough to decide equality.
                    let uncertain = &x[a] | &x[b];
                    ((&diff & &uncertain) == diff).into()
                }
                Instruction::AddWrap(a, b, width)
                | Instruction::SubWrap(a, b, width)
                | Instruction::AddWide(a, b, width)
                | Instruction::UMul(a, b, width) => arithmetic(&x[a], &x[b], width),
                Instruction::SMul(a, b, aw, bw) => arithmetic(&x[a], &x[b], (aw + bw) as usize),
                Instruction::Lt(a, b)
                | Instruction::Le(a, b)
                | Instruction::Gt(a, b)
                | Instruction::Ge(a, b) => (!x[a].is_zero() || !x[b].is_zero()).into(),
            };
        }
    }
}
