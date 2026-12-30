//! Native limb primitives called directly from the current process's JIT.
//! No opcode or graph lookup at run time. Source slices may coincide, but
//! each instruction owns a fresh result slot, disjoint from both operands.
use super::{limbs, write_digits};
use crate::sim::memory::Memory;
use num_bigint::BigUint;
use std::slice;

// Widths are specialization constants, never user data. Matching calls are
// emitted only by emit.rs, for independently sized, low-limb-first slots.
pub(super) type Binary =
    unsafe extern "C" fn(*mut u64, *const u64, *const u64, usize, usize, usize);

macro_rules! binary {
    ($name:ident, |$dst:ident, $a:ident, $b:ident, $w:ident, $aw:ident, $bw:ident| $body:expr) => {
        pub(super) unsafe extern "C" fn $name(
            out: *mut u64,
            left: *const u64,
            right: *const u64,
            $w: usize,
            $aw: usize,
            $bw: usize,
        ) {
            // SAFETY: each slot spans ceil(width / 64) initialized limbs
            // and an instruction can only consume earlier slots or inputs.
            let ($dst, $a, $b) = unsafe {
                (
                    slice::from_raw_parts_mut(out, $w.div_ceil(64)),
                    slice::from_raw_parts(left, $aw.div_ceil(64)),
                    slice::from_raw_parts(right, $bw.div_ceil(64)),
                )
            };
            $body
        }
    };
}
binary!(add, |d, a, b, w, aw, bw| limbs::add(d, a, b, w));
binary!(sub, |d, a, b, w, aw, bw| limbs::sub(d, a, b, w));
binary!(umul, |d, a, b, w, aw, bw| limbs::mul(
    d, a, b, aw, bw, false
));
binary!(smul, |d, a, b, w, aw, bw| limbs::mul(d, a, b, aw, bw, true));
binary!(cat, |d, a, b, w, aw, bw| limbs::cat(d, a, b, bw));
binary!(arithmetic_mask, |d, a, b, w, aw, bw| {
    let unknown = a.iter().chain(b).any(|&word| word != 0);
    d.fill(0u64.wrapping_sub(u64::from(unknown)));
    *d.last_mut().unwrap() >>= 64 * d.len() - w;
});

pub(super) unsafe extern "C" fn extract(
    out: *mut u64,
    source: *const u64,
    w: usize,
    sw: usize,
    low: usize,
) {
    // SAFETY: the checked source contains [low, low+w); result is disjoint.
    unsafe {
        limbs::slice(
            slice::from_raw_parts_mut(out, w.div_ceil(64)),
            slice::from_raw_parts(source, sw.div_ceil(64)),
            low,
            w,
        )
    }
}

pub(super) unsafe extern "C" fn read(
    banks: *const Memory<BigUint>,
    index: usize,
    address: usize,
    invalid: u64,
    result: *mut u64,
    mask: *mut u64,
    bits: usize,
) {
    // SAFETY: only the checked port index is used for pointer arithmetic.
    // Dynamic addresses go through the ordinary bounds-checked read.
    let (bank, out) = unsafe {
        (
            &*banks.add(index),
            slice::from_raw_parts_mut(result, bits.div_ceil(64)),
        )
    };
    let word = bank.observed(address);
    if let Some(word) = word {
        write_digits(out, &word.value);
    } else {
        out.fill(0);
    }
    if !mask.is_null() {
        // SAFETY: the mask plane has the same layout, in separate storage.
        let x = unsafe { slice::from_raw_parts_mut(mask, out.len()) };
        if invalid != 0 {
            write_digits(x, &bank.full);
        } else if let Some(word) = word {
            write_digits(x, &word.known);
            for limb in x.iter_mut() {
                *limb = !*limb;
            }
            *x.last_mut().unwrap() &= u64::MAX >> (64 * out.len() - bits);
        } else {
            x.fill(0);
        }
    }
}

// The generated comparison selects its predicate from the returned order.
// Bit 1 of the mask summary means at least one disagreement is known.
pub(super) unsafe extern "C" fn compare(
    left: *const u64,
    right: *const u64,
    lx: *const u64,
    rx: *const u64,
    size: usize,
) -> u64 {
    // SAFETY: operands of a comparison always have the same checked width.
    let (a, b) = unsafe {
        (
            slice::from_raw_parts(left, size),
            slice::from_raw_parts(right, size),
        )
    };
    let order = match a.iter().rev().cmp(b.iter().rev()) {
        std::cmp::Ordering::Less => 0,
        std::cmp::Ordering::Equal => 1,
        std::cmp::Ordering::Greater => 2,
    };
    if lx.is_null() {
        return order;
    }
    // SAFETY: mask slots are present together on the tracked path.
    let (x, y) = unsafe {
        (
            slice::from_raw_parts(lx, size),
            slice::from_raw_parts(rx, size),
        )
    };
    let mut summary = 0;
    for i in 0..size {
        let unknown = x[i] | y[i];
        summary |= u64::from(unknown != 0);
        summary |= u64::from((a[i] ^ b[i]) & !unknown != 0) << 1;
    }
    order | (summary << 2)
}
