//! Bound read-ahead for files and V1 snapshots. Stdin must work with a
//! producer that waits for each response before sending its next line.
use super::*;

pub(super) fn run<const STRUCTURED: bool>(
    plan: &SimulationPlan,
    reader: impl BufRead,
    out: &mut Trace<impl Write>,
    interactive: bool,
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
    let mut lines = reader.lines();
    // Do not let the decoded input and expectation maps evict each other
    // before comparison. Limit the packed cells as well as the row count.
    let cells = design
        .signals
        .iter()
        .filter(|s| matches!(s.role, Role::Input))
        .count()
        + 2 * outputs.ports.len();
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
        // A mismatch in the accepted prefix precedes any later parse error.
        if !batch.is_empty() {
            let (trace, failure) = sim
                .replay_prefix(&batch)
                .map_err(|e| stream.fail(count + 1, e, out))?;
            for (i, row) in rows.drain(..trace.len()).enumerate() {
                count += 1;
                let old = trace.before(i).map(|v| {
                    convert(v, &mut before);
                    before.as_slice()
                });
                convert(trace.after(i), &mut after);
                let compared = row
                    .report::<STRUCTURED>(design, count, &outputs, old, &after, &mut encoded)
                    .map_err(|e| stream.fail(count, e, out))?;
                checked += usize::from(compared);
                stream.record(count, &encoded, out)?;
            }
            if let Some(e) = failure {
                return Err(stream.fail(count + 1, stream.at(count + 1, e), out));
            }
        }
        if let Some(e) = pending {
            return Err(stream.fail(count + 1, e, out));
        }
        if batch.len() < limit {
            break;
        }
    }
    stream.finish(count, checked, "orc", out)
}

fn convert(input: &[u128], output: &mut [BigUint]) {
    for (dst, &v) in output.iter_mut().zip(input) {
        // Reuse the destination digits across observations.
        dst.assign_from_slice(&[
            v as u32,
            (v >> 32) as u32,
            (v >> 64) as u32,
            (v >> 96) as u32,
        ]);
    }
}
