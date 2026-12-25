//! Count requested sizes on a separate replay, never in the ordinary build.
//! One reallocation counts as one request for the full new size. This isn't RSS.
use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

#[derive(Clone, Copy, Default)]
pub struct Counts {
    pub requests: u64,
    pub bytes: u64,
}

thread_local! {
    // A const-initialized scalar with no destructor avoids allocator recursion.
    static COUNTS: Cell<Option<Counts>> = const { Cell::new(None) };
}

fn record(size: usize) {
    if let Some(mut counts) = COUNTS.get() {
        counts.requests = counts.requests.wrapping_add(1);
        counts.bytes = counts.bytes.wrapping_add(size as u64);
        COUNTS.set(Some(counts));
    }
}

struct Counter;

// SAFETY: calls go to System with the original arguments and return its
// unmodified results. The bookkeeping uses no heap operations or locks.
unsafe impl GlobalAlloc for Counter {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        record(layout.size());
        unsafe { System.alloc(layout) }
    }

    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        record(layout.size());
        unsafe { System.alloc_zeroed(layout) }
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        unsafe { System.dealloc(ptr, layout) }
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        record(new_size);
        unsafe { System.realloc(ptr, layout, new_size) }
    }
}

#[global_allocator]
static ALLOCATOR: Counter = Counter;

pub fn count<T>(run: impl FnOnce() -> T) -> (T, Counts) {
    COUNTS.set(Some(Counts::default()));
    let result = run();
    (result, COUNTS.take().unwrap())
}
