//! Restore one exact integer per output port for both native replay probes.
use super::common::Captures;
use num_bigint::BigUint;
use xumi::sim::OrcTrace;

pub(super) fn convert(trace: &OrcTrace, ports: usize) -> Result<Captures, String> {
    let mut values = Vec::new();
    let mut has_before = Vec::with_capacity(trace.len());
    let mut phases = trace.len();
    if !trace.is_empty() && trace.before(trace.len() - 1).is_some() {
        phases += trace.len() - usize::from(trace.before(0).is_none());
    }
    values
        .try_reserve_exact(phases.checked_mul(ports).ok_or("trace too wide")?)
        .map_err(|e| format!("cannot reserve converted trace: {e}"))?;
    for i in 0..trace.len() {
        let before = trace.before(i);
        has_before.push(before.is_some());
        for pins in [Some(trace.after(i)), before].into_iter().flatten() {
            let start = values.len();
            values.resize(start + ports, BigUint::ZERO);
            trace.copy_outputs(pins, &mut values[start..]);
        }
    }
    Ok(Captures { values, has_before })
}
