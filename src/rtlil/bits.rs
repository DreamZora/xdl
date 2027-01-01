//! LSB-first lowering of binary operations on width-checked bit vectors.
use crate::ir::Bin;

pub(crate) trait Logic {
    type Bit: Clone;
    fn zero(&mut self) -> Self::Bit;
    fn one(&mut self) -> Self::Bit;
    fn invert(&mut self, a: Self::Bit) -> Self::Bit;
    fn gate(&mut self, op: &'static str, a: Self::Bit, b: Self::Bit) -> Self::Bit;
    fn choose(&mut self, sel: Self::Bit, t: Self::Bit, f: Self::Bit) -> Self::Bit;
}

pub(crate) fn binary<L: Logic>(ctx: &mut L, op: Bin, a: &[L::Bit], b: &[L::Bit]) -> Vec<L::Bit> {
    use Bin::*;
    debug_assert!(!a.is_empty() && !b.is_empty());
    debug_assert!(matches!(op, Cat | UMul | SMul) || a.len() == b.len());
    match op {
        Cat => [b, a].concat(),
        UMul | SMul => product(ctx, a, b, op == SMul),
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

// Reduce the partial products to two rows with a Dadda tree. Generate
// columns from low to high, but keep carries separated by compression
// level so a carry never feeds another compressor on the same level.
// Like other primitive gate networks, a partially unknown input may leave
// some outputs known even when a behavioral multiply would return all X.
fn product<L: Logic>(ctx: &mut L, a: &[L::Bit], b: &[L::Bit], signed: bool) -> Vec<L::Bit> {
    use std::collections::VecDeque;
    let width = a.len() + b.len();
    // Negating a partial product bit equals inverting it minus one.
    // The sum of all corrections modulo 2^(A+B) is
    // 2^(A-1) + 2^(B-1) + 2^(A+B-1). Merge coincident positions.
    let corrections: &[usize] = if !signed || width == 2 {
        &[]
    } else if a.len() == b.len() {
        &[a.len(), width - 1]
    } else {
        &[a.len() - 1, b.len() - 1, width - 1]
    };
    let mut result = Vec::with_capacity(width);
    let mut terms = VecDeque::new();
    let mut levels = Vec::new();
    let mut height = 2;
    while height < a.len().min(b.len()) + usize::from(signed) {
        levels.push((height, Vec::new()));
        height += height / 2;
    }
    let mut prefix = Vec::new();
    let mut outgoing = Vec::new();
    for k in 0..width {
        let low = k.saturating_sub(b.len() - 1);
        for (i, bit) in a.iter().enumerate().take(k + 1).skip(low) {
            let j = k - i;
            let term = ctx.gate("$_AND_", bit.clone(), b[j].clone());
            let negative = (i == a.len() - 1) ^ (j == b.len() - 1);
            terms.push_back(if signed && negative {
                ctx.invert(term)
            } else {
                term
            });
        }

        if corrections.contains(&k) {
            terms.push_back(ctx.one());
        }
        for (target, incoming) in levels.iter_mut().rev() {
            // A full adder removes two bits of height. An odd excess
            // needs one half adder. Both send one bit to the next column.
            let excess = (terms.len() + incoming.len()).saturating_sub(*target);
            for remaining in (1..=excess).rev().step_by(2) {
                let x = terms.pop_front().unwrap();
                let y = terms.pop_front().unwrap();
                let p = ctx.gate("$_XOR_", x.clone(), y.clone());
                if remaining >= 2 {
                    let z = terms.pop_front().unwrap();
                    terms.push_back(ctx.gate("$_XOR_", p.clone(), z.clone()));
                    outgoing.push(ctx.choose(p, z, x));
                } else {
                    terms.push_back(p);
                    outgoing.push(ctx.gate("$_AND_", x, y));
                }
            }
            terms.extend(incoming.drain(..));
            std::mem::swap(incoming, &mut outgoing);
            debug_assert!(terms.len() <= *target);
        }
        debug_assert!(terms.len() <= 2);
        // A pair (p, g) sends carry c to p ? c : g. The first
        // active column has c=0, so compute its carry directly.
        let x = terms.pop_front().unwrap_or_else(|| ctx.zero());
        let (propagate, generate) = if let Some(y) = terms.pop_front() {
            let p = ctx.gate("$_XOR_", x.clone(), y.clone());
            let g = if prefix.is_empty() {
                ctx.gate("$_AND_", x, y)
            } else {
                x
            };
            (p, g)
        } else if !prefix.is_empty() {
            (x, ctx.zero())
        } else {
            result.push(x);
            continue;
        };
        if k + 1 < width {
            prefix.push((propagate.clone(), generate));
        }
        result.push(propagate);
    }
    let start = width - prefix.len();
    prefix_carries(ctx, &mut prefix);
    for (bit, (_, carry)) in result[start..].iter_mut().zip(prefix) {
        *bit = ctx.gate("$_XOR_", bit.clone(), carry);
    }
    result
}

// Brent-Kung scan. In the upward pass combine adjacent equal-size
// ranges. A range starting at the first bit already knows its carry,
// so it needs no group propagate. Fill the gaps on the way down.
fn prefix_carries<L: Logic>(ctx: &mut L, pairs: &mut [(L::Bit, L::Bit)]) {
    // Short chains overlap the late arrivals from the centre columns
    // of the reduction tree. Avoid paying for a full prefix network here.
    if pairs.len() <= 16 {
        for i in 1..pairs.len() {
            let (p, g) = pairs[i].clone();
            pairs[i].1 = ctx.choose(p, pairs[i - 1].1.clone(), g);
        }
        return;
    }
    let mut step = 1;
    while step * 2 <= pairs.len() {
        for i in (2 * step - 1..pairs.len()).step_by(2 * step) {
            let (p, g) = pairs[i].clone();
            pairs[i].1 = ctx.choose(p.clone(), pairs[i - step].1.clone(), g);
            if i + 1 > 2 * step {
                pairs[i].0 = ctx.gate("$_AND_", p, pairs[i - step].0.clone());
            }
        }
        step *= 2;
    }
    while step > 1 {
        step /= 2;
        for i in (3 * step - 1..pairs.len()).step_by(2 * step) {
            let (p, g) = pairs[i].clone();
            pairs[i].1 = ctx.choose(p, pairs[i - step].1.clone(), g);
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
    fn exhaustive_rectangular_products() {
        let signed = |n: u32, width| ((n << (32 - width)) as i32) >> (32 - width);
        for aw in 1..=6 {
            for bw in 1..=6 {
                for x in 0..1u32 << aw {
                    for y in 0..1u32 << bw {
                        let a = bits(x, aw);
                        let b = bits(y, bw);
                        let full = (signed(x, aw) * signed(y, bw)) as u32;
                        for (op, expect) in [(Bin::UMul, x * y), (Bin::SMul, full)] {
                            assert_eq!(
                                binary(&mut Eval, op, &a, &b),
                                bits(expect, aw + bw),
                                "{aw}'d{x} {op:?} {bw}'d{y}"
                            );
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn odd_and_non_power_of_two_carry_spans() {
        // Vary both inputs across the short-chain cutoff, then cross
        // successive prefix-tree levels. Evaluate the two products in
        // 128 bits without using the compressor or its correction rule.
        let mut seed = 4937u64;
        let mut word = |width: usize| {
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
            let raw = seed >> (64 - width);
            let sign = 1 << (width - 1);
            let signed = (raw ^ sign) as i128 - sign as i128;
            let bits: Vec<_> = (0..width).map(|i| raw >> i & 1 != 0).collect();
            (bits, raw as u128, signed)
        };
        for aw in [1, 2, 3, 8, 9, 11, 16, 31, 32, 63, 64] {
            for bw in [1, 3, 7, 8, 9, 10, 11, 16, 17, 33, 64] {
                for _ in 0..8 {
                    let (a, x, sx) = word(aw);
                    let (b, y, sy) = word(bw);
                    for (op, expected) in [(Bin::UMul, x * y), (Bin::SMul, (sx * sy) as u128)] {
                        let result = binary(&mut Eval, op, &a, &b);
                        assert_eq!(result.len(), aw + bw);
                        for (i, bit) in result.into_iter().enumerate() {
                            assert_eq!(bit, (expected >> i) & 1 != 0, "{op:?} {aw}x{bw} bit {i}");
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn products_crossing_native_words() {
        // (-2^64) * (-2^127) has just bit 191 set. As unsigned values
        // both factors are powers of two with that same product.
        let mut a = [false; 65];
        let mut b = [false; 128];
        a[64] = true;
        b[127] = true;
        let mut expected = [false; 193];
        expected[191] = true;
        for op in [Bin::UMul, Bin::SMul] {
            assert_eq!(binary(&mut Eval, op, &a, &b), expected);
        }
        // 1'b1 interpreted as -1 times an asymmetric positive operand.
        let mut positive = [false; 129];
        positive[1] = true;
        let mut minus_two = [true; 130];
        minus_two[0] = false;
        assert_eq!(binary(&mut Eval, Bin::SMul, &[true], &positive), minus_two);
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
