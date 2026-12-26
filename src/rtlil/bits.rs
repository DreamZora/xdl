//! LSB-first lowering of binary operations on width-checked unsigned values.
use crate::ir::Bin;

pub(super) trait Logic {
    type Bit: Clone;
    fn zero(&mut self) -> Self::Bit;
    fn one(&mut self) -> Self::Bit;
    fn invert(&mut self, a: Self::Bit) -> Self::Bit;
    fn gate(&mut self, op: &'static str, a: Self::Bit, b: Self::Bit) -> Self::Bit;
    fn choose(&mut self, sel: Self::Bit, t: Self::Bit, f: Self::Bit) -> Self::Bit;
}

pub(super) fn binary<L: Logic>(ctx: &mut L, op: Bin, a: &[L::Bit], b: &[L::Bit]) -> Vec<L::Bit> {
    use Bin::*;
    debug_assert!(!a.is_empty() && !b.is_empty());
    debug_assert!(op == Cat || a.len() == b.len());
    match op {
        Cat => [b, a].concat(),
        AddWrap | AddWide | SubWrap => {
            let wide = op == AddWide;
            let mut out = Vec::with_capacity(a.len() + usize::from(wide));
            let mut carry = if op == SubWrap { ctx.one() } else { ctx.zero() };
            for (x, y) in a.iter().zip(b) {
                let y = if op == SubWrap {
                    ctx.invert(y.clone())
                } else {
                    y.clone()
                };
                let propagate = ctx.gate("$_XOR_", x.clone(), y);
                out.push(ctx.gate("$_XOR_", propagate.clone(), carry.clone()));
                // Equal bits generate their common value, differing bits pass carry.
                if wide || out.len() < a.len() {
                    carry = ctx.choose(propagate, carry, x.clone());
                }
            }
            if wide {
                out.push(carry);
            }
            out
        }
        And => lanes(ctx, "$_AND_", a, b),
        Or => lanes(ctx, "$_OR_", a, b),
        Xor => lanes(ctx, "$_XOR_", a, b),
        Eq | Ne | Lt | Le | Gt | Ge => {
            let ordered = !matches!(op, Eq | Ne);
            let (a, b) = if matches!(op, Gt | Le) {
                (b, a)
            } else {
                (a, b)
            };
            let (diff, right) = compare(ctx, a, b, ordered);
            let test = if ordered {
                ctx.gate("$_AND_", diff, right)
            } else {
                diff
            };
            vec![if matches!(op, Eq | Ge | Le) {
                ctx.invert(test)
            } else {
                test
            }]
        }
    }
}

fn lanes<L: Logic>(ctx: &mut L, gate: &'static str, a: &[L::Bit], b: &[L::Bit]) -> Vec<L::Bit> {
    a.iter()
        .zip(b)
        .map(|(x, y)| ctx.gate(gate, x.clone(), y.clone()))
        .collect()
}

// Return whether the words differ and, for ordered comparisons, the right bit
// at their most significant difference. Split contiguous ranges so gate depth
// grows logarithmically even for odd widths. Equality needs no selection tree.
fn compare<L: Logic>(ctx: &mut L, a: &[L::Bit], b: &[L::Bit], ordered: bool) -> (L::Bit, L::Bit) {
    if a.len() == 1 {
        return (ctx.gate("$_XOR_", a[0].clone(), b[0].clone()), b[0].clone());
    }
    let mid = a.len() / 2;
    let (low, low_bit) = compare(ctx, &a[..mid], &b[..mid], ordered);
    let (high, high_bit) = compare(ctx, &a[mid..], &b[mid..], ordered);
    let right = if ordered {
        ctx.choose(high.clone(), high_bit, low_bit)
    } else {
        low_bit
    };
    (ctx.gate("$_OR_", low, high), right)
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Eval;
    impl Logic for Eval {
        type Bit = bool;

        fn zero(&mut self) -> bool {
            false
        }
        fn one(&mut self) -> bool {
            true
        }
        fn invert(&mut self, a: bool) -> bool {
            !a
        }
        fn gate(&mut self, op: &'static str, a: bool, b: bool) -> bool {
            match op {
                "$_AND_" => a & b,
                "$_OR_" => a | b,
                "$_XOR_" => a ^ b,
                _ => panic!("unexpected primitive {op}"),
            }
        }
        fn choose(&mut self, sel: bool, t: bool, f: bool) -> bool {
            if sel {
                t
            } else {
                f
            }
        }
    }

    fn bits(value: u32, width: usize) -> Vec<bool> {
        (0..width).map(|i| value & (1 << i) != 0).collect()
    }

    #[test]
    fn exhaustive_unsigned_pairs() {
        use Bin::*;
        for w in 1..=5 {
            let mask = (1u32 << w) - 1;
            for x in 0..=mask {
                for y in 0..=mask {
                    let a = bits(x, w);
                    let b = bits(y, w);
                    for (op, expected, width) in [
                        (And, x & y, w),
                        (Or, x | y, w),
                        (Xor, x ^ y, w),
                        (AddWrap, (x + y) & mask, w),
                        (SubWrap, x.wrapping_sub(y) & mask, w),
                        (AddWide, x + y, w + 1),
                        (Cat, x << w | y, 2 * w),
                        (Eq, u32::from(x == y), 1),
                        (Ne, u32::from(x != y), 1),
                        (Lt, u32::from(x < y), 1),
                        (Le, u32::from(x <= y), 1),
                        (Gt, u32::from(x > y), 1),
                        (Ge, u32::from(x >= y), 1),
                    ] {
                        assert_eq!(
                            binary(&mut Eval, op, &a, &b),
                            bits(expected, width),
                            "{x} {op:?} {y} at width {w}"
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn concatenation_and_carry_across_native_words() {
        let z = [false; 129];
        let mut one = z;
        one[0] = true;
        let ones = binary(&mut Eval, Bin::SubWrap, &z, &one);
        assert_eq!(ones, [true; 129]);
        let wide = binary(&mut Eval, Bin::AddWide, &ones, &one);
        assert_eq!(wide, binary(&mut Eval, Bin::Cat, &[true], &z));
        assert_eq!(&wide[..129], &z);
        assert!(wide[129]);
        let high = &wide[1..];
        assert_eq!(binary(&mut Eval, Bin::Gt, high, &one), [true]);
        assert_eq!(binary(&mut Eval, Bin::Lt, high, &ones), [true]);
    }
}
