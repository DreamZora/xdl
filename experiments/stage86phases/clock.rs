// This file is copied only into the isolated Linux diagnostic build.
// The parent uses the same CLOCK_MONOTONIC origin, even across exec.
use rustix::time::{clock_gettime, ClockId};
use std::cell::RefCell;

pub fn now() -> u64 {
    let t = clock_gettime(ClockId::Monotonic);
    t.tv_sec as u64 * 1_000_000_000 + t.tv_nsec as u64
}

#[derive(Default)]
struct Trace {
    first: u64,
    previous: u64,
    active: usize,
    nanos: [u64; COUNT],
    calls: [u32; COUNT],
}

thread_local! {
    static TRACE: RefCell<Trace> = RefCell::new(Trace::default());
}

impl Trace {
    fn close(&mut self) {
        let end = now();
        self.nanos[self.active] += end - self.previous;
        self.calls[self.active] += 1;
        self.previous = end;
    }
}

pub fn start() {
    TRACE.with_borrow_mut(|trace| {
        let first = now();
        *trace = Trace { first, previous: first, active: REQUEST, ..Trace::default() };
    });
}

pub fn enter(next: usize) {
    TRACE.with_borrow_mut(|trace| {
        trace.close();
        trace.active = next;
    });
}

pub fn finish(ready: u64) {
    TRACE.with_borrow_mut(|trace| {
        trace.close();
        eprintln!("[{}, {}, {}, {:?}, {:?}]", ready, trace.first, trace.previous,
                  trace.nanos, trace.calls);
    });
}
