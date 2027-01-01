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
    pub(super) samples: Vec<Page<jit::Batch>>,
    events: Vec<Page<Rows<Event>>>,
}

impl ReplayCache {
    pub(crate) fn begin_request(&mut self) {
        self.reused = false;
    }

    pub(crate) fn reused(&self) -> bool {
        self.reused
    }
}

// Split once when admitting a bounded text snapshot. Keep line endings in
// the cache key but strip them for parsing, just like BufRead::lines.
#[derive(Clone, Copy)]
pub(super) struct Source<'a> {
    pub(super) text: &'a str,
    lines: &'a [&'a str],
}

impl<'a> Source<'a> {
    pub(super) fn records(self) -> impl Iterator<Item = &'a str> {
        self.lines.iter().map(|&raw| match raw.strip_suffix('\n') {
            Some(line) => line.strip_suffix('\r').unwrap_or(line),
            None => raw,
        })
    }
}

pub(super) struct Page<T> {
    text: Box<str>,
    data: T,
}

// Reuse an unchanged page at its original position. New pages are staged
// until all observations pass so a rejected edit cannot evict good inputs.
pub(super) struct Refresh<'a, T> {
    saved: &'a mut Vec<Page<T>>,
    rest: Source<'a>,
    active: &'a str,
    changed: Vec<(usize, Page<T>)>,
    count: usize,
}

impl<'a, T> Refresh<'a, T> {
    pub(super) fn new(saved: &'a mut Vec<Page<T>>, source: Source<'a>) -> Self {
        Self {
            saved,
            rest: source,
            active: "",
            changed: Vec::new(),
            count: 0,
        }
    }

    pub(super) fn next(&mut self, limit: usize) -> Option<(Source<'a>, Option<&mut T>)> {
        if self.rest.lines.is_empty() {
            return None;
        }
        let (lines, remaining) = self.rest.lines.split_at(limit.min(self.rest.lines.len()));
        self.rest.lines = remaining;
        let size = lines.iter().map(|line| line.len()).sum();
        (self.active, self.rest.text) = self.rest.text.split_at(size);
        let page = self
            .saved
            .get_mut(self.count)
            .filter(|entry| entry.text.as_ref() == self.active)
            .map(|entry| &mut entry.data);
        self.count += 1;
        Some((
            Source {
                text: self.active,
                lines,
            },
            page,
        ))
    }

    pub(super) fn replace(&mut self, data: T) {
        self.changed.push((
            self.count - 1,
            Page {
                text: self.active.into(),
                data,
            },
        ));
    }

    // Only a complete hit (including the final length) counts as reused.
    pub(super) fn commit(self) -> bool {
        let reused = self.changed.is_empty() && self.count == self.saved.len();
        self.saved.truncate(self.count);
        for (index, page) in self.changed {
            if index == self.saved.len() {
                self.saved.push(page);
            } else {
                self.saved[index] = page;
            }
        }
        reused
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
fn admitted<'a>(design: &Design, text: &'a str) -> Option<Vec<&'a str>> {
    if text.len() > 4 << 20 {
        return None;
    }
    let limit = (256 * 1024 / cells(design).max(1)).min(8192);
    let lines: Vec<_> = text.split_inclusive('\n').take(limit + 1).collect();
    (lines.len() <= limit).then_some(lines)
}

pub(crate) fn orc_snapshot(
    plan: &SimulationPlan,
    events: bool,
    text: &str,
    out: &mut Trace<impl Write>,
    expectations: Expectations,
    cache: Option<&mut ReplayCache>,
) -> Result<()> {
    debug_assert!(cache.as_deref().is_none_or(|state| !state.reused()));
    let design = plan.design();
    let lines = cache.as_ref().and_then(|_| admitted(design, text));
    let source = lines.as_deref().map(|lines| Source { text, lines });
    let cache = cache.zip(source);
    if !events {
        #[cfg(feature = "llvm-orc")]
        return jit::run::<true>(plan, text.as_bytes(), out, false, cache);
        #[cfg(not(feature = "llvm-orc"))]
        return orc::<true>(plan, text.as_bytes(), out, false);
    }
    let mut sim = orc_events(plan)?;
    let Some((cache, source)) = cache else {
        return replay_events::<true>(design, sim, text.as_bytes(), out, expectations);
    };
    let outputs = Outputs::new(sim.outputs());
    let stream = Stream::<true> {
        design,
        kind: "event",
    };
    let mut count = 0;
    let mut checked = 0;
    let mut lines = out.lines();
    let mut step = |row: &Event, count: usize, out: &mut JsonLines<'_, _>| {
        let compared = row
            .report::<true>(design, count, &mut sim, &outputs, expectations, out)
            .map_err(|e| stream.fail(count, stream.at(count, e), out))?;
        checked += usize::from(compared);
        stream.record(count, out)
    };
    // Event rows are names and numbers, never indices into the old graph.
    // Validate against the current ports on every call, even on a cache hit.
    let mut refresh = Refresh::new(&mut cache.events, source);
    while let Some((body, old)) = refresh.next(32) {
        if let Some(rows) = old {
            let mut cursor = 0;
            while cursor < rows.len() {
                count += 1;
                step(rows.next(&mut cursor), count, &mut lines)?;
            }
        } else {
            let mut rows = Rows::<Event>::new(body.text.len());
            for raw in body.records() {
                count += 1;
                let row = stream
                    .parse(count, raw)
                    .map_err(|e| stream.fail(count, e, &mut lines))?;
                step(&row, count, &mut lines)?;
                rows.push(&row);
            }
            refresh.replace(rows);
        }
    }
    stream.finish(count, checked, "orc", &mut lines)?;
    cache.reused = refresh.commit();
    Ok(())
}

#[cfg(all(test, feature = "llvm-orc"))]
mod tests {
    use super::*;
    use xumi::project::{Build, Project};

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
    fn cached_pages_consume_new_state_and_report_full_hits_only() {
        let src = "module counter(in c: clock,in r: bit,in a:bit,out y:uint[8]){
             sync rising(c) reset high(r) {reg q:uint[8]=0 next q=a ? q +% 1 : q drive y=q}
        }";
        let d = Project::default()
            .build(&[("c".into(), src.into())].into(), "c", &Values::new())
            .unwrap();
        let mut cache = ReplayCache::default();
        let reset = "{\"inputs\":{\"r\":1,\"a\":0}}\n";
        let step = "{\"inputs\":{\"r\":0,\"a\":1}}\n";
        let original = format!("{reset}{}", step.repeat(63));
        let (first, err) = run(&mut cache, &d, &original, false);
        assert!(err.is_none() && !cache.reused());
        let page = cache.samples[1].text.as_ptr();
        // Only the first page changes. Reusing the second page cannot skip
        // its execution: its first pre-edge value is now one smaller.
        let edit = original.replacen("\"a\":1", "\"a\":0", 1);
        let (edited, err) = run(&mut cache, &d, &edit, false);
        assert!(err.is_none() && !cache.reused());
        assert_eq!(page, cache.samples[1].text.as_ptr());
        assert_ne!(first, edited);
        let row = edited.as_slice().lines().nth(32).unwrap().unwrap();
        let value: Value = serde_json::from_str(&row).unwrap();
        assert_eq!(value["before"]["y"], 30);
        assert_eq!(value["after"]["y"], 31);
        let (restored, err) = run(&mut cache, &d, &original, false);
        assert!(err.is_none() && !cache.reused());
        assert_eq!(restored, first);
        let short = format!("{reset}{}", step.repeat(31));
        for hit in [false, true] {
            let (shorter, err) = run(&mut cache, &d, &short, false);
            assert!(err.is_none());
            assert_eq!(cache.reused(), hit);
            assert_eq!(shorter.as_slice().lines().count(), 33);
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
        assert!(cache.samples.is_empty() && cache.events.is_empty());
    }
}
