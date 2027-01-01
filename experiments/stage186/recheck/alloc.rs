// Append to a *copy* of the phase probe in the disposable builds. Keep the
// allocator and all I/O out of the delivery CLI and the timed A/R/B probes.
mod observe {
    use std::alloc::{GlobalAlloc, Layout, System};
    use std::mem::MaybeUninit;
    use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering::Relaxed};
    use std::time::Instant;

    pub static ENABLED: AtomicBool = AtomicBool::new(false);
    struct Recorder;
    #[global_allocator]
    static ALLOC: Recorder = Recorder;
    static COUNT: AtomicUsize = AtomicUsize::new(0);
    static STATS: [[AtomicUsize; 4]; 2] = [const { [const { AtomicUsize::new(0) }; 4] }; 2];

    // No allocating operations or diagnostics are allowed inside GlobalAlloc.
    fn faults() -> usize {
        let mut usage = MaybeUninit::uninit();
        // SAFETY: getrusage initializes the output on success.
        unsafe {
            if libc::getrusage(libc::RUSAGE_SELF, usage.as_mut_ptr()) == 0 {
                usage.assume_init().ru_minflt as usize
            } else {
                usize::MAX
            }
        }
    }

    // SAFETY: forward the exact layout and pointer to System. The probe is
    // single-threaded; recording does not allocate or change returned memory.
    unsafe impl GlobalAlloc for Recorder {
        unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
            System.alloc(layout)
        }

        unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
            System.realloc(ptr, layout, new_size)
        }

        unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
            System.dealloc(ptr, layout)
        }

        unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
            if layout.size() < 512 * 1024 || !ENABLED.load(Relaxed) {
                return System.alloc_zeroed(layout);
            }
            let mapped = libc::mallinfo2().hblkhd;
            let before = faults();
            let start = Instant::now();
            let ptr = System.alloc_zeroed(layout);
            let ns = start.elapsed().as_nanos() as usize;
            let after = faults();
            let delta = libc::mallinfo2().hblkhd.saturating_sub(mapped);
            if let Some(row) = STATS.get(COUNT.fetch_add(1, Relaxed)) {
                row[0].store(layout.size(), Relaxed);
                row[1].store(ns, Relaxed);
                row[2].store(after.wrapping_sub(before), Relaxed);
                row[3].store(delta, Relaxed);
            }
            ptr
        }
    }

    pub fn report() {
        assert_eq!(COUNT.load(Relaxed), 2);
        for row in &STATS {
            let [bytes, ns, faults, mmap_bytes] = row.each_ref().map(|v| v.load(Relaxed));
            eprintln!(
                "{}",
                serde_json::json!({"bytes":bytes, "ns":ns, "faults":faults, "mmap_bytes":mmap_bytes})
            );
        }
    }
}
