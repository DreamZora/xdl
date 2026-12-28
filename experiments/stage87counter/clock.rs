// Added only to the extracted src/vectors.rs of each diagnostic build.
// Consecutive intervals cover the worker from a complete V1 request to flush.
thread_local! {
    static CLOCK87: std::cell::RefCell<(std::time::Instant, [u64; 11], usize)> =
        std::cell::RefCell::new((std::time::Instant::now(), [0; 11], 0));
}

pub fn start87() {
    CLOCK87.with_borrow_mut(|state| *state = (std::time::Instant::now(), [0; 11], 0));
}

#[inline]
pub fn mark87(phase: usize) {
    CLOCK87.with_borrow_mut(|(previous, totals, rows)| {
        let now = std::time::Instant::now();
        totals[phase] += (now - *previous).as_nanos() as u64;
        *previous = now;
        *rows += usize::from(phase == 7);
    });
}

pub fn finish87() {
    mark87(10);
    CLOCK87.with_borrow(|(_, totals, rows)| eprintln!("[{}, {:?}]", rows, totals));
}
