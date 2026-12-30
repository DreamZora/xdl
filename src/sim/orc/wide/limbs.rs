//! Allocation-free operators on low-limb-first words. The plan supplies exact
//! slice lengths and zero padding in the top input limbs. Every operation
//! overwrites the entire destination and restores the padding invariant.

fn trim(dst: &mut [u64], width: usize) {
    *dst.last_mut().unwrap() &= u64::MAX >> (64 * dst.len() - width);
}

pub(super) fn add(dst: &mut [u64], a: &[u64], b: &[u64], width: usize) {
    let mut carry = false;
    for ((out, &x), &y) in dst.iter_mut().zip(a).zip(b) {
        (*out, carry) = x.carrying_add(y, carry);
    }
    // A widening add of two full limbs needs a separate carry limb.
    if let Some(high) = dst.get_mut(a.len()) {
        *high = u64::from(carry);
    }
    trim(dst, width);
}

pub(super) fn sub(dst: &mut [u64], a: &[u64], b: &[u64], width: usize) {
    let mut borrow = false;
    for ((out, &x), &y) in dst.iter_mut().zip(a).zip(b) {
        (*out, borrow) = x.borrowing_sub(y, borrow);
    }
    trim(dst, width);
}

// Shift by less than a limb, including a possible final spill limb. The
// destination length determines whether the spill fits in the logical word.
fn shifted(words: &[u64], shift: usize, mut spill: u64) -> impl Iterator<Item = u64> + '_ {
    words.iter().copied().chain([0]).map(move |word| {
        let combined = (word << shift) | spill;
        spill = if shift == 0 { 0 } else { word >> (64 - shift) };
        combined
    })
}

fn subtract_shifted(dst: &mut [u64], words: &[u64], shift: usize) {
    let mut borrow = false;
    for (out, word) in dst[shift / 64..]
        .iter_mut()
        .zip(shifted(words, shift % 64, 0))
    {
        (*out, borrow) = out.borrowing_sub(word, borrow);
    }
}

pub(super) fn mul(dst: &mut [u64], a: &[u64], b: &[u64], aw: usize, bw: usize, signed: bool) {
    dst.fill(0);
    for (i, &x) in a.iter().enumerate() {
        if x == 0 {
            continue;
        }
        let mut carry = 0;
        for (out, &y) in dst[i..].iter_mut().zip(b) {
            (*out, carry) = x.carrying_mul_add(y, *out, carry);
        }
        // No earlier row can reach this limb.
        if let Some(high) = dst.get_mut(i + b.len()) {
            *high = carry;
        }
    }
    // Negative operands represent x - 2^aw or y - 2^bw. The cross term
    // 2^(aw+bw) drops out, so only two shifted subtractions are needed.
    if signed {
        if a[(aw - 1) / 64] >> ((aw - 1) % 64) != 0 {
            subtract_shifted(dst, b, aw);
        }
        if b[(bw - 1) / 64] >> ((bw - 1) % 64) != 0 {
            subtract_shifted(dst, a, bw);
        }
    }
    trim(dst, aw + bw);
}

pub(super) fn slice(dst: &mut [u64], a: &[u64], low: usize, width: usize) {
    let src = &a[low / 64..];
    let shift = low % 64;
    if shift == 0 {
        dst.copy_from_slice(&src[..dst.len()]);
    } else {
        let upper = src[1..].iter().copied().chain([0]);
        for ((out, &x), y) in dst.iter_mut().zip(src).zip(upper) {
            *out = (x >> shift) | (y << (64 - shift));
        }
    }
    trim(dst, width);
}

pub(super) fn cat(dst: &mut [u64], hi: &[u64], lo: &[u64], low_width: usize) {
    let (bottom, top) = dst.split_at_mut(low_width / 64);
    bottom.copy_from_slice(&lo[..bottom.len()]);
    let shift = low_width % 64;
    if shift == 0 {
        top.copy_from_slice(hi);
    } else {
        for (out, word) in top.iter_mut().zip(shifted(hi, shift, lo[bottom.len()])) {
            *out = word;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use num_bigint::{BigInt, BigUint};

    fn bits(value: &BigUint, width: usize) -> Vec<u64> {
        assert!(value.bits() <= width as u64);
        let mut digits = value.to_u64_digits();
        digits.resize(width.div_ceil(64), 0);
        digits
    }

    #[test]
    fn carry_and_borrow_across_every_limb() {
        for width in [
            1usize, 63, 64, 65, 128, 129, 255, 256, 257, 511, 512, 513, 1024, 2048, 4096,
        ] {
            let modulus = BigUint::from(1u32) << width;
            let max = bits(&(&modulus - 1u32), width);
            let zero = bits(&BigUint::ZERO, width);
            let one = bits(&1u32.into(), width);
            let mut out = vec![u64::MAX; max.len()];
            add(&mut out, &max, &one, width);
            assert_eq!(out, zero);
            sub(&mut out, &zero, &one, width);
            assert_eq!(out, max);
            out.resize((width + 1).div_ceil(64), u64::MAX);
            add(&mut out, &max, &one, width + 1);
            assert_eq!(out, bits(&modulus, width + 1));
        }
    }

    fn patterns(width: usize) -> [BigUint; 4] {
        let sign = BigUint::from(1u32) << (width - 1);
        let max = (&sign << 1usize) - 1u32;
        [BigUint::ZERO, &max / 3u32, sign, max]
    }

    fn signed(x: &BigUint, width: usize) -> BigInt {
        let value = BigInt::from(x.clone());
        if x.bit((width - 1) as u64) {
            value - (BigInt::from(1u32) << width)
        } else {
            value
        }
    }

    #[test]
    fn unequal_widths_and_padding_match_integer_arithmetic() {
        for (aw, bw) in [
            (1, 257),
            (63, 65),
            (192, 64),
            (129, 257),
            (512, 512),
            (4096, 129),
        ] {
            let width = aw + bw;
            let modulus = BigInt::from(1u32) << width;
            for x in patterns(aw) {
                for y in patterns(bw) {
                    let (a, b) = (bits(&x, aw), bits(&y, bw));
                    let mut out = vec![u64::MAX; width.div_ceil(64)];
                    mul(&mut out, &a, &b, aw, bw, false);
                    assert_eq!(out, bits(&(&x * &y), width));
                    mul(&mut out, &a, &b, aw, bw, true);
                    let prod = signed(&x, aw) * signed(&y, bw);
                    let result = ((prod + &modulus) % &modulus).to_biguint().unwrap();
                    assert_eq!(out, bits(&result, width));
                    cat(&mut out, &a, &b, bw);
                    assert_eq!(out, bits(&((&x << bw) | &y), width));
                    let mut recovered = vec![u64::MAX; a.len()];
                    slice(&mut recovered, &out, bw, aw);
                    assert_eq!(recovered, a);
                    recovered.resize(b.len(), u64::MAX);
                    slice(&mut recovered, &out, 0, bw);
                    assert_eq!(recovered, b);
                }
            }
        }
    }
}
