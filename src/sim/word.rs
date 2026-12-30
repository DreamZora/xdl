//! Select a representation for the whole checked graph, including intermediate
//! carries and concatenations. All expression IDs use the same representation.
use super::{memory::Memory, plan::Instruction, Design};
use num_bigint::BigUint;
use num_traits::{One, ToPrimitive, Zero};
use std::ops::{Add, BitAnd, BitOr, BitXor, Mul, Shl};

pub(super) enum Bank {
    U64(State<u64>),
    U128(State<u128>),
    Big(State<BigUint>),
}

impl Bank {
    pub(super) fn new(design: &Design, n: usize) -> Self {
        let width = design
            .nodes
            .iter()
            .map(|n| n.ty.width())
            .chain(design.signals.iter().map(|s| s.ty.width()))
            .chain(design.memories.iter().map(|m| m.width))
            .max()
            .unwrap_or(1);
        match width {
            0..=64 => Self::U64(State::new(n)),
            65..=128 => Self::U128(State::new(n)),
            _ => Self::Big(State::new(n)),
        }
    }

    pub(super) fn name(&self) -> &'static str {
        match self {
            Self::U64(_) => "u64",
            Self::U128(_) => "u128",
            Self::Big(_) => "biguint",
        }
    }
}

// Dispatch outside the node loop. Each arm is statically specialized.
macro_rules! with_bank {
    ($bank:expr, $state:ident => $body:expr) => {
        match $bank {
            Bank::U64($state) => $body,
            Bank::U128($state) => $body,
            Bank::Big($state) => $body,
        }
    };
}
pub(super) use with_bank;

pub trait Word: Clone + Ord + Zero + One + From<bool> + ToPrimitive {
    const MAX_BITS: usize;
    fn load(&mut self, value: &BigUint);
    fn store(&self, out: &mut BigUint);
    fn snapshot(&self) -> BigUint {
        let mut out = BigUint::ZERO;
        self.store(&mut out);
        out
    }
    fn mask(width: usize) -> Self;
    fn slice(&self, low: usize, width: usize) -> Self;
    fn add_wrap(&self, rhs: &Self, width: usize) -> Self;
    fn sub_wrap(&self, rhs: &Self, width: usize) -> Self;
    fn signed_product(&self, rhs: &Self, a: usize, b: usize) -> Self;
}

macro_rules! native {
    ($t:ty, $convert:ident) => {
        impl Word for $t {
            const MAX_BITS: usize = <$t>::BITS as usize;
            fn load(&mut self, value: &BigUint) {
                *self = value.$convert().expect("validated value fits graph width");
            }
            fn store(&self, out: &mut BigUint) {
                *out = (*self).into();
            }
            fn mask(width: usize) -> Self {
                // Widths are positive. A full word shifts by zero.
                Self::MAX >> (Self::BITS as usize - width)
            }
            fn slice(&self, low: usize, width: usize) -> Self {
                (self >> low) & Self::mask(width)
            }
            fn add_wrap(&self, rhs: &Self, width: usize) -> Self {
                self.wrapping_add(*rhs) & Self::mask(width)
            }
            fn sub_wrap(&self, rhs: &Self, width: usize) -> Self {
                self.wrapping_sub(*rhs) & Self::mask(width)
            }
            fn signed_product(&self, rhs: &Self, a: usize, b: usize) -> Self {
                // Flipping and subtracting the sign bit sign-extends a word.
                let extend = |value: $t, width: usize| {
                    let sign = (1 as $t) << (width - 1);
                    (value ^ sign).wrapping_sub(sign)
                };
                extend(*self, a).wrapping_mul(extend(*rhs, b)) & Self::mask(a + b)
            }
        }
    };
}
native!(u64, to_u64);
native!(u128, to_u128);

impl Word for BigUint {
    const MAX_BITS: usize = 1 << 20;
    fn load(&mut self, value: &BigUint) {
        self.clone_from(value);
    }
    fn store(&self, out: &mut BigUint) {
        out.clone_from(self);
    }
    fn mask(width: usize) -> Self {
        (Self::one() << width) - 1u32
    }
    fn slice(&self, low: usize, width: usize) -> Self {
        let shifted = self >> low;
        if shifted.bits() <= width as u64 {
            shifted
        } else {
            shifted & Self::mask(width)
        }
    }
    fn add_wrap(&self, rhs: &Self, width: usize) -> Self {
        let mut sum = self + rhs;
        if sum.bits() > width as u64 {
            sum.set_bit(width as u64, false);
        }
        sum
    }
    fn sub_wrap(&self, rhs: &Self, width: usize) -> Self {
        if self < rhs {
            (Self::one() << width) - (rhs - self)
        } else {
            self - rhs
        }
    }
    fn signed_product(&self, rhs: &Self, a: usize, b: usize) -> Self {
        // (x - sign_x * 2^a)(y - sign_y * 2^b) modulo 2^(a+b).
        // Multiply at the original widths, even for highly asymmetric inputs.
        let mut product = self * rhs;
        if self.bit((a - 1) as u64) {
            product = product.sub_wrap(&(rhs << a), a + b);
        }
        if rhs.bit((b - 1) as u64) {
            product = product.sub_wrap(&(self << b), a + b);
        }
        product
    }
}

pub(super) struct State<T> {
    pub values: Vec<T>,
    // Explicit events and implicit programs with uninitialized RAM track uninitialized bits.
    pub unknown: Vec<T>,
    pub(super) memories: Vec<Memory<T>>,
    // Used only during explicit simultaneous register updates.
    pub(super) event_writes: Vec<(usize, T, T)>,
}

impl<T: Word> State<T> {
    fn new(count: usize) -> Self {
        Self {
            values: vec![T::zero(); count],
            unknown: Vec::new(),
            memories: Vec::new(),
            event_writes: Vec::new(),
        }
    }

    pub(super) fn settle(&mut self, code: &[Instruction])
    where
        for<'b> &'b T: Add<Output = T>
            + Mul<Output = T>
            + BitAnd<Output = T>
            + BitOr<Output = T>
            + BitXor<Output = T>
            + Shl<usize, Output = T>,
        for<'b> T: BitOr<&'b T, Output = T>,
    {
        let v = &mut self.values;
        for (id, &op) in code.iter().enumerate() {
            v[id] = match op {
                Instruction::Copy(a) => v[a].clone(),
                Instruction::Read(index, addr) => {
                    let address = addr.map_or(0, |a| v[a].to_usize().unwrap_or(usize::MAX));
                    self.memories[index]
                        .observed(address)
                        .map_or_else(T::zero, |word| word.value.clone())
                }
                Instruction::Not(a) => v[a].is_zero().into(),
                Instruction::Mux(c, a, b) => v[if v[c].is_zero() { b } else { a }].clone(),
                Instruction::Slice(value, low, width) => v[value].slice(low, width),
                Instruction::AddWrap(a, b, width) => v[a].add_wrap(&v[b], width),
                Instruction::SubWrap(a, b, width) => v[a].sub_wrap(&v[b], width),
                Instruction::AddWide(a, b, _) => &v[a] + &v[b],
                Instruction::UMul(a, b, _) => &v[a] * &v[b],
                Instruction::SMul(a, b, aw, bw) => {
                    v[a].signed_product(&v[b], aw as usize, bw as usize)
                }
                Instruction::And(a, b) => &v[a] & &v[b],
                Instruction::Or(a, b, _) => &v[a] | &v[b],
                Instruction::Xor(a, b) => &v[a] ^ &v[b],
                Instruction::Eq(a, b) => (v[a] == v[b]).into(),
                Instruction::Ne(a, b) => (v[a] != v[b]).into(),
                Instruction::Lt(a, b) => (v[a] < v[b]).into(),
                Instruction::Le(a, b) => (v[a] <= v[b]).into(),
                Instruction::Gt(a, b) => (v[a] > v[b]).into(),
                Instruction::Ge(a, b) => (v[a] >= v[b]).into(),
                Instruction::Cat(a, b, width) => (&v[a] << width) | &v[b],
            };
        }
    }
}
