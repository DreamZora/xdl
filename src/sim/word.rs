//! Select a representation for the whole checked graph, including intermediate
//! carries and concatenations. All expression IDs use the same representation.
use super::{Bin, Design, Id, Op};
use num_bigint::BigUint;
use num_traits::{One, ToPrimitive, Zero};
use std::ops::{Add, BitAnd, BitOr, BitXor, Shl};

pub(super) enum Bank {
    U64(State<u64>),
    U128(State<u128>),
    Big(State<BigUint>),
}

impl Bank {
    pub(super) fn new(design: &Design) -> Self {
        let width = design
            .nodes
            .iter()
            .map(|n| n.ty.width())
            .chain(design.signals.iter().map(|s| s.ty.width()))
            .max()
            .unwrap_or(1);
        let n = design.nodes.len() + design.signals.len();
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

pub(super) trait Word: Clone + Ord + Zero + One + From<bool> {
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
}

macro_rules! native {
    ($t:ty, $convert:ident) => {
        impl Word for $t {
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
        }
    };
}
native!(u64, to_u64);
native!(u128, to_u128);

impl Word for BigUint {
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
}

pub(super) struct State<T> {
    pub values: Vec<T>,
    // Only explicit events track uninitialized bits.
    pub unknown: Vec<T>,
}

impl<T: Word> State<T> {
    fn new(count: usize) -> Self {
        Self {
            values: vec![T::zero(); count],
            unknown: Vec::new(),
        }
    }

    pub(super) fn settle(&mut self, design: &Design, references: &[Id])
    where
        for<'b> &'b T: Add<Output = T>
            + BitAnd<Output = T>
            + BitOr<Output = T>
            + BitXor<Output = T>
            + Shl<usize, Output = T>,
        for<'b> T: BitOr<&'b T, Output = T>,
    {
        let nodes = &design.nodes;
        let v = &mut self.values;
        for (id, node) in nodes.iter().enumerate() {
            let width = node.ty.width();
            v[id] = match node.op {
                Op::Const(_) => continue,
                Op::Ref(_) => v[references[id]].clone(),
                Op::Not(a) => v[a].is_zero().into(),
                Op::Mux(c, a, b) => v[if v[c].is_zero() { b } else { a }].clone(),
                Op::Slice { value, low } => v[value].slice(low, width),
                Op::Binary(kind, left, right) => {
                    let (a, b) = (&v[left], &v[right]);
                    match kind {
                        Bin::AddWrap => a.add_wrap(b, width),
                        Bin::SubWrap => a.sub_wrap(b, width),
                        // The checked result includes the carry or both operands.
                        Bin::AddWide => a + b,
                        Bin::Cat => (a << nodes[right].ty.width()) | b,
                        Bin::And => a & b,
                        Bin::Or => a | b,
                        Bin::Xor => a ^ b,
                        Bin::Eq => (a == b).into(),
                        Bin::Ne => (a != b).into(),
                        Bin::Lt => (a < b).into(),
                        Bin::Le => (a <= b).into(),
                        Bin::Gt => (a > b).into(),
                        Bin::Ge => (a >= b).into(),
                    }
                }
            };
        }
    }
}
