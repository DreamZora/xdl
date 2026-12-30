//! V1 owns an immutable copy of the entire stimulus. Match the bytes, never
//! a path, file metadata or a generation number. Only decoded inputs and
//! user expectations survive; every new request gets a fresh runner.
use super::*;
mod packed;
pub(super) use packed::Rows;

#[derive(Default)]
pub(crate) struct ReplayCache {
    pub(super) reused: bool,
    #[cfg(feature = "llvm-orc")]
    pub(super) samples: Option<(Box<str>, jit::Batches)>,
    events: Option<(Box<str>, Rows<Event>)>,
}

impl ReplayCache {
    pub(crate) fn begin_request(&mut self) {
        self.reused = false;
    }

    pub(crate) fn reused(&self) -> bool {
        self.reused
    }
}

// Input and both observation phases, in 128-bit chunks.
pub(super) fn cells(design: &Design) -> usize {
    design
        .signals
        .iter()
        .map(|s| {
            let repeats = match s.role {
                Role::Input => 1,
                Role::Output { .. } => 2,
                _ => 0,
            };
            repeats * s.ty.width().div_ceil(128)
        })
        .sum()
}

// This is a retention policy, not a limit on accepted files. Large streams
// still use bounded read-ahead. Charge expected ports as well as inputs.
fn fits(design: &Design, text: &str) -> bool {
    if text.len() > 4 << 20 {
        return false;
    }
    let cells = cells(design);
    let rows = text.lines().count();
    rows <= 8192 && rows.saturating_mul(cells) <= 256 * 1024
}

pub(crate) fn orc_snapshot(
    plan: &SimulationPlan,
    events: bool,
    text: &str,
    out: &mut Trace<impl Write>,
    expectations: Expectations,
    cache: Option<&mut ReplayCache>,
) -> Result<()> {
    let design = plan.design();
    let cache = cache.filter(|_| fits(design, text));
    if !events {
        #[cfg(feature = "llvm-orc")]
        return jit::run::<true>(plan, text.as_bytes(), out, false, cache.map(|c| (c, text)));
        #[cfg(not(feature = "llvm-orc"))]
        return orc::<true>(plan, text.as_bytes(), out, false);
    }
    let mut sim = orc_events(plan)?;
    let Some(cache) = cache else {
        return replay_events::<true>(design, sim, text.as_bytes(), out, expectations);
    };
    let outputs = Outputs::new(sim.outputs());
    let stream = Stream::<true> {
        design,
        kind: "event",
    };
    let mut count = 0;
    let mut checked = 0;
    let mut line = Vec::with_capacity(256);
    let mut step = |row: &Event, out: &mut Trace<_>| {
        count += 1;
        let compared = row
            .report::<true>(design, count, &mut sim, &outputs, expectations, &mut line)
            .map_err(|e| stream.fail(count, stream.at(count, e), out))?;
        checked += usize::from(compared);
        stream.record(count, &line, out)
    };
    // Event rows are names and numbers, never indices into the old graph.
    // Validate against the current ports on every call, even on a cache hit.
    cache.reused = cache
        .events
        .as_ref()
        .is_some_and(|(old, _)| old.as_ref() == text);
    if cache.reused() {
        let rows = &mut cache.events.as_mut().unwrap().1;
        let mut cursor = 0;
        while cursor < rows.len() {
            step(rows.next(&mut cursor), out)?;
        }
        stream.finish(count, checked, "orc", out)
    } else {
        let mut rows = Rows::<Event>::new();
        for (i, raw) in text.as_bytes().lines().enumerate() {
            let row = stream
                .decode(i + 1, raw)
                .map_err(|e| stream.fail(i + 1, e, out))?;
            step(&row, out)?;
            rows.push(&row);
        }
        stream.finish(count, checked, "orc", out)?;
        cache.events = Some((text.into(), rows));
        Ok(())
    }
}

#[cfg(all(test, feature = "llvm-orc"))]
mod tests {
    use super::*;
    use xdl::project::{Build, Project};

    fn build(width: usize, op: &str) -> Build {
        let file =
            format!("module sum(in a:uint[{width}], out y:uint[{width}]){{ drive y=a {op} 1 }}");
        Project::default()
            .build(&[("top".into(), file)].into(), "top", &Values::new())
            .unwrap()
    }

    fn run(
        cache: &mut ReplayCache,
        design: &Build,
        text: &str,
        events: bool,
    ) -> (Vec<u8>, Option<Error>) {
        cache.begin_request();
        let mut rows = Vec::new();
        let result = orc_snapshot(
            design.simulation_plan().unwrap(),
            events,
            text,
            &mut Trace::new(&mut rows, NonZeroUsize::MIN),
            Expectations::Check,
            Some(cache),
        );
        (rows, result.err())
    }

    #[test]
    fn exact_snapshots_replay_after_failure_but_packed_inputs_cannot_cross_plans() {
        let mut cache = ReplayCache::default();
        let original = build(257, "+%");
        let good = "{\"inputs\":{\"a\":1},\"expect\":{\"y\":2}}\n".repeat(65);
        let (first, error) = run(&mut cache, &original, &good, false);
        assert!(error.is_none() && !cache.reused());
        let (repeat, error) = run(&mut cache, &original, &good, false);
        assert!(error.is_none() && cache.reused());
        assert_eq!(first, repeat);
        // The same byte length and the same file name are not a match.
        let changed = good.replacen("\"y\":2", "\"y\":3", 1);
        for text in [&changed, &good] {
            let other = build(257, "-%");
            let (prefix, error) = run(
                &mut cache,
                if text == &good { &other } else { &original },
                text,
                false,
            );
            assert_eq!(error.unwrap().code, "E_MISMATCH");
            assert!(prefix.is_empty() && !cache.reused());
        }
        let (restored, error) = run(&mut cache, &original, &good, false);
        assert!(error.is_none() && cache.reused());
        assert_eq!(restored, first);
        drop(original);
        let rebuilt = build(257, "+%");
        let (restored, error) = run(&mut cache, &rebuilt, &good, false);
        assert!(error.is_none() && !cache.reused());
        assert_eq!(restored, first);
    }

    #[test]
    fn event_cache_revalidates_and_reevaluates_every_row() {
        let mut cache = ReplayCache::default();
        let text = "{\"inputs\":{\"a\":7}}\n";
        let (a, e) = run(&mut cache, &build(8, "+%"), text, true);
        assert!(e.is_none() && !cache.reused());
        let (b, e) = run(&mut cache, &build(8, "-%"), text, true);
        assert!(e.is_none() && cache.reused());
        assert_ne!(a, b);
        let (prefix, e) = run(&mut cache, &build(2, "-%"), text, true);
        assert!(prefix.is_empty());
        assert_eq!(e.unwrap().code, "E_VECTOR");
    }

    #[test]
    fn optional_checks_and_unknowns_survive_multiple_rewinds() {
        let original = build(8, "+%");
        let mut cache = ReplayCache::default();
        let text =
            "{\"inputs\":{\"a\":7}}\n{\"inputs\":{\"a\":8},\"expect\":{\"y\":9}}\n".repeat(37);
        for events in [false, true] {
            let (first, error) = run(&mut cache, &original, &text, events);
            assert!(error.is_none() && !cache.reused());
            for _ in 0..2 {
                let (next, error) = run(&mut cache, &original, &text, events);
                assert!(error.is_none() && cache.reused());
                assert_eq!(next, first);
            }
        }
        let source = "module t(in c: clock, in r: bit, out y:bit){
            sync rising(c) reset high(r) { reg q:bit=0 next q=!q drive y=q }
        }";
        let clocked = Project::default()
            .build(
                &[("clk".into(), source.into())].into(),
                "clk",
                &Values::new(),
            )
            .unwrap();
        let text = r#"{"inputs":{"r":1,"c":0},"expect":{"y":null}}
{"inputs":{"r":1,"c":1},"expect":{"y":0}}
{"inputs":{"r":0,"c":0}}
{"inputs":{"r":0,"c":1},"expect":{"y":1}}"#;
        let (first, error) = run(&mut cache, &clocked, text, true);
        assert!(error.is_none() && !cache.reused());
        for _ in 0..2 {
            let (next, error) = run(&mut cache, &clocked, text, true);
            assert!(error.is_none() && cache.reused());
            assert_eq!(first, next);
        }
    }

    #[test]
    fn retention_limits_do_not_limit_valid_traces() {
        let original = build(8, "+%");
        let mut cache = ReplayCache::default();
        let text = "{\"inputs\":{\"a\":0}}\n".repeat(8193);
        for events in [false, true] {
            let (rows, error) = run(&mut cache, &original, &text, events);
            assert!(error.is_none());
            assert_eq!(rows.as_slice().lines().count(), 8194);
        }
        assert!(cache.samples.is_none() && cache.events.is_none());
    }
}
