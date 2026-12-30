//! Bound read-ahead for files and V1 snapshots. Stdin must work with a
//! producer that waits for each response before sending its next line.
use super::*;
use xdl::sim::{Orc, OrcInputs};

pub(super) struct Batches {
    chunks: Vec<OrcInputs<'static>>,
    rows: snapshot::Rows<Row>,
}

enum Samples<'a> {
    FromFile(&'a [Row]),
    FromCache(&'a mut snapshot::Rows<Row>, &'a mut usize),
}

pub(super) fn run<const STRUCTURED: bool>(
    plan: &SimulationPlan,
    reader: impl BufRead,
    out: &mut Trace<impl Write>,
    interactive: bool,
    mut cache: Option<(&mut ReplayCache, &str)>,
) -> Result<()> {
    let design = plan.design();
    let stream = Stream::<STRUCTURED> {
        design,
        kind: "sample",
    };
    let mut sim = plan.orc()?;
    let outputs = Outputs::new(sim.outputs());
    let mut before = vec![BigUint::ZERO; outputs.ports.len()];
    let mut after = before.clone();
    let mut encoded = Vec::with_capacity(256);
    let mut count = 0;
    let mut checked = 0;
    let mut execute = |sim: &mut Orc<'_>,
                       batch: &OrcInputs<'_>,
                       mut rows: Samples<'_>,
                       count: &mut usize,
                       out: &mut Trace<_>| {
        let (trace, failure) = sim
            .replay_prefix(batch)
            .map_err(|e| stream.fail(*count + 1, e, out))?;
        for i in 0..trace.len() {
            let row = match &mut rows {
                Samples::FromFile(rows) => &rows[i],
                Samples::FromCache(rows, cursor) => rows.next(cursor),
            };
            *count += 1;
            let old = trace.before(i).map(|v| {
                trace.copy_outputs(v, &mut before);
                before.as_slice()
            });
            trace.copy_outputs(trace.after(i), &mut after);
            let compared = row
                .report::<STRUCTURED>(design, *count, &outputs, old, &after, &mut encoded)
                .map_err(|e| stream.fail(*count, e, out))?;
            checked += usize::from(compared);
            stream.record(*count, &encoded, out)?;
        }
        if let Some(e) = failure {
            return Err(stream.fail(*count + 1, stream.at(*count + 1, e), out));
        }
        Ok(())
    };

    if let Some((state, text)) = cache.as_mut() {
        if let Some((_, saved)) = state.samples.as_mut().filter(|(old, saved)| {
            old.as_ref() == *text && saved.chunks.first().is_some_and(|first| sim.accepts(first))
        }) {
            let mut cursor = 0;
            for chunk in &saved.chunks {
                execute(
                    &mut sim,
                    chunk,
                    Samples::FromCache(&mut saved.rows, &mut cursor),
                    &mut count,
                    out,
                )?;
            }
            state.reused = true;
            return stream.finish(count, checked, "orc", out);
        }
    }

    let mut lines = reader.lines();
    // Do not let the decoded input and expectation maps evict each other
    // before comparison. Limit the packed cells as well as the row count.
    let cells = snapshot::cells(design);
    let mut saved = Batches {
        chunks: Vec::new(),
        rows: snapshot::Rows::new(),
    };
    let limit = if interactive {
        1
    } else {
        (1024 / cells.max(1)).clamp(1, 32)
    };
    let mut rows = Vec::with_capacity(limit);
    loop {
        let mut batch = sim.batch();
        let mut pending = None;
        for line in lines.by_ref().take(limit) {
            let index = count + rows.len() + 1;
            let result = stream.decode::<Row>(index, line).and_then(|row| {
                row.validate(design, index, |v| sim.validate(v, true))
                    .and_then(|()| sim.push(&mut batch, &row.inputs.0))
                    .map_err(|e| stream.at(index, e))?;
                Ok(row)
            });
            match result {
                Ok(row) => rows.push(row),
                Err(e) => {
                    pending = Some(e);
                    break;
                }
            }
        }
        let partial = batch.len() < limit;
        // A mismatch in the accepted prefix precedes any later parse error.
        if !batch.is_empty() {
            execute(&mut sim, &batch, Samples::FromFile(&rows), &mut count, out)?;
            if cache.is_some() {
                saved.chunks.push(batch.into_owned());
                for row in &rows {
                    saved.rows.push(row);
                }
            }
            rows.clear();
        }
        if let Some(e) = pending {
            return Err(stream.fail(count + 1, e, out));
        }
        if partial {
            break;
        }
    }
    stream.finish(count, checked, "orc", out)?;
    if let Some((cache, text)) = cache {
        cache.samples = Some((text.into(), saved));
    }
    Ok(())
}
