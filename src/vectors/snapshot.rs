//! V1 owns an immutable copy of the entire stimulus. Match the bytes, never
//! a path, file metadata or a generation number. Only decoded inputs and
//! user expectations survive; every new request gets a fresh runner.
use super::*;

#[derive(Default)]
pub(crate) struct ReplayCache {
    reused: bool,
    events: Option<(Box<str>, Vec<Event>)>,
}

impl ReplayCache {
    pub(crate) fn begin_request(&mut self) {
        self.reused = false;
    }

    pub(crate) fn reused(&self) -> bool {
        self.reused
    }
}

// This is a retention policy, not a limit on accepted files. Large streams
// still use bounded read-ahead. Charge expected ports as well as inputs.
fn fits(design: &Design, text: &str) -> bool {
    if text.len() > 4 << 20 {
        return false;
    }
    let cells = design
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
        .sum::<usize>();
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
    if !events {
        return orc::<true>(plan, text.as_bytes(), out, false);
    }
    let mut sim = orc_events(plan)?;
    let design = plan.design();
    let Some(cache) = cache.filter(|_| fits(design, text)) else {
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
        for row in &cache.events.as_ref().unwrap().1 {
            step(row, out)?;
        }
        stream.finish(count, checked, "orc", out)
    } else {
        let mut rows = Vec::new();
        for (i, raw) in text.as_bytes().lines().enumerate() {
            let row = stream
                .decode(i + 1, raw)
                .map_err(|e| stream.fail(i + 1, e, out))?;
            step(&row, out)?;
            rows.push(row);
        }
        stream.finish(count, checked, "orc", out)?;
        cache.events = Some((text.into(), rows));
        Ok(())
    }
}
