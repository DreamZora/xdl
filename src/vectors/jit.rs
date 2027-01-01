//! Bound read-ahead for files and V1 snapshots. Stdin must work with a
//! producer that waits for each response before sending its next line.
use super::*;
use xumi::sim::{Orc, OrcInputs};

pub(super) struct Batch {
    inputs: OrcInputs<'static>,
    rows: snapshot::Rows<Row>,
}

enum Samples<'a> {
    FromFile(&'a [Row]),
    FromCache(&'a mut snapshot::Rows<Row>),
}

pub(super) fn run<const STRUCTURED: bool>(
    plan: &SimulationPlan,
    reader: impl BufRead,
    out: &mut Trace<impl Write>,
    interactive: bool,
    cache: Option<(&mut ReplayCache, snapshot::Source<'_>)>,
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
    let mut lines = out.lines();
    let mut count = 0;
    let mut checked = 0;
    let mut execute = |sim: &mut Orc<'_>,
                       batch: &OrcInputs<'_>,
                       mut rows: Samples<'_>,
                       count: &mut usize,
                       out: &mut JsonLines<'_, _>| {
        let (trace, failure) = sim
            .replay_prefix(batch)
            .map_err(|e| stream.fail(*count + 1, e, out))?;
        let mut cursor = 0;
        for i in 0..trace.len() {
            let row = match &mut rows {
                Samples::FromFile(rows) => &rows[i],
                Samples::FromCache(rows) => rows.next(&mut cursor),
            };
            *count += 1;
            let old = trace.before(i).map(|v| {
                trace.copy_outputs(v, &mut before);
                before.as_slice()
            });
            trace.copy_outputs(trace.after(i), &mut after);
            let compared = row
                .report::<STRUCTURED>(design, *count, &outputs, old, &after, out)
                .map_err(|e| stream.fail(*count, e, out))?;
            checked += usize::from(compared);
            stream.record(*count, out)?;
        }
        if let Some(e) = failure {
            return Err(stream.fail(*count + 1, stream.at(*count + 1, e), out));
        }
        Ok(())
    };

    let mut records = reader.lines();
    let mut refresh = cache.map(|(state, text)| {
        (
            snapshot::Refresh::new(&mut state.samples, text),
            &mut state.reused,
        )
    });
    // Do not let the decoded input and expectation maps evict each other
    // before comparison. Limit the packed cells as well as the row count.
    let cells = snapshot::cells(design);
    let limit = if interactive {
        1
    } else {
        (1024 / cells.max(1)).clamp(1, 32)
    };
    let mut rows = Vec::with_capacity(limit);
    loop {
        let mut raw = if let Some((pages, _)) = &mut refresh {
            let Some((body, old)) = pages.next(limit) else {
                break;
            };
            if let Some(saved) = old.filter(|item| sim.accepts(&item.inputs)) {
                execute(
                    &mut sim,
                    &saved.inputs,
                    Samples::FromCache(&mut saved.rows),
                    &mut count,
                    &mut lines,
                )?;
                continue;
            }
            Some((body.records(), body.text.len()))
        } else {
            None
        };
        let mut batch = sim.batch();
        let mut pending = None;
        for _ in 0..limit {
            let index = count + rows.len() + 1;
            let next = match &mut raw {
                Some((lines, _)) => lines.next().map(|line| stream.parse::<Row>(index, line)),
                None => records.next().map(|line| stream.decode::<Row>(index, line)),
            };
            let Some(result) = next else { break };
            let result = result.and_then(|row| {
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
            execute(
                &mut sim,
                &batch,
                Samples::FromFile(&rows),
                &mut count,
                &mut lines,
            )?;
            if let (Some((pages, _)), Some((_, bytes))) = (&mut refresh, raw) {
                let mut saved = snapshot::Rows::<Row>::new(bytes);
                for row in &rows {
                    saved.push(row);
                }
                pages.replace(Batch {
                    inputs: batch.into_owned(),
                    rows: saved,
                });
            }
            rows.clear();
        }
        if let Some(e) = pending {
            return Err(stream.fail(count + 1, e, &mut lines));
        }
        if partial {
            break;
        }
    }
    stream.finish(count, checked, "orc", &mut lines)?;
    if let Some((pages, hit)) = refresh {
        *hit = pages.commit();
    }
    Ok(())
}
