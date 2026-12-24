//! Track uninitialized bits alongside the ordinary two-state evaluator.
//! A masked bit's numeric value is arbitrary. Never let that value influence
//! a bit marked known. This does not add X or Z to the stimulus alphabet.
use super::{Bin, Circuit, Op};
use num_bigint::BigUint;
use num_traits::{One, Zero};

pub(super) fn mask(width: usize) -> BigUint {
    (BigUint::one() << width) - 1u32
}

impl Circuit<'_> {
    pub(super) fn settle_tracked(&mut self, unknown: &mut [BigUint]) {
        self.settle();
        let nodes = &self.design.nodes;
        let v = &self.values;
        for (id, node) in nodes.iter().enumerate() {
            let width = node.ty.width();
            let x = &*unknown;
            unknown[id] = match node.op {
                Op::Const(_) => continue,
                Op::Ref(_) => x[self.references[id]].clone(),
                Op::Not(a) => x[a].clone(),
                Op::Slice { value, low } => (&x[value] >> low) & mask(width),
                Op::Mux(c, a, b) if x[c].is_zero() => x[if v[c].is_zero() { b } else { a }].clone(),
                Op::Mux(_, a, b) => &x[a] | &x[b] | (&v[a] ^ &v[b]),
                Op::Binary(_, a, b) if x[a].is_zero() && x[b].is_zero() => BigUint::ZERO,
                Op::Binary(kind, a, b) => match kind {
                    Bin::Cat => (&x[a] << nodes[b].ty.width()) | &x[b],
                    Bin::And => (&x[a] & &x[b]) | (&x[a] & &v[b]) | (&x[b] & &v[a]),
                    Bin::Or => {
                        let ones = mask(width);
                        (&x[a] & &x[b]) | (&x[a] & (&ones ^ &v[b])) | (&x[b] & (ones ^ &v[a]))
                    }
                    Bin::Xor => &x[a] | &x[b],
                    Bin::Eq | Bin::Ne => {
                        let diff = &v[a] ^ &v[b];
                        // One definitely unequal bit is enough to decide equality.
                        BigUint::from((&diff & (&x[a] | &x[b])) == diff)
                    }
                    _ => mask(width),
                },
            };
        }
    }
}
