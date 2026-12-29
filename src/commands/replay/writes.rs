//! Check actual single-port write strobes against the declared acceptance edges.
//! The caller supplies active-high, logical bit order and includes reset edges.
use super::contract::object;
use num_bigint::BigUint;
use num_traits::Zero;
use serde::{Deserialize, Deserializer};
use serde_json::{json, value::RawValue, Number, Value};
use std::collections::BTreeMap;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Contract<'a> {
    edges: Vec<u64>,
    latency: usize,
    depth: u64,
    width: u64,
    #[serde(borrow)]
    accepted: Vec<Vec<&'a RawValue>>,
    #[serde(borrow)]
    observed: Vec<Vec<&'a RawValue>>,
    #[serde(default, deserialize_with = "present")]
    sampled_edges: Option<Vec<u64>>,
    #[serde(default, deserialize_with = "present")]
    merged: Option<bool>,
}

// An explicit null must not switch a masked check back to whole words.
fn present<'de, T: Deserialize<'de>, D: Deserializer<'de>>(d: D) -> Result<Option<T>, D::Error> {
    T::deserialize(d).map(Some)
}

struct Write {
    sequence: usize,
    event: u64,
    address: u64,
    data: BigUint,
    mask: BigUint,
}

fn number(value: &BigUint) -> Number {
    value.to_string().parse().expect("unsigned decimal")
}

impl Write {
    fn word(&self) -> Value {
        json!([self.address, number(&self.data)])
    }

    fn masked(&self) -> Value {
        json!([self.address, number(&self.data), number(&self.mask)])
    }
}

#[derive(Default)]
struct Schedule {
    by_edge: BTreeMap<u64, Vec<Write>>,
    bits: u64,
    zero_masks: usize,
}

impl Contract<'_> {
    fn validate(&self) -> Result<(), String> {
        if self.width == 0 || self.depth == 0 {
            return Err("width and depth must be positive".into());
        }
        if self.edges.first().is_none_or(|e| *e == 0) || self.edges.windows(2).any(|p| p[0] >= p[1])
        {
            return Err("invalid edge calendar".into());
        }
        if let Some(samples) = &self.sampled_edges {
            if samples != &self.edges {
                let i = self
                    .edges
                    .iter()
                    .zip(samples)
                    .take_while(|(a, b)| a == b)
                    .count();
                return Err(format!(
                    "observation calendar at sample {}: expected {}, got {}",
                    i + 1,
                    json!(self.edges.get(i)),
                    json!(samples.get(i))
                ));
            }
        } else if self.merged.is_some() {
            return Err("merged requires sampled_edges".into());
        }
        Ok(())
    }

    fn schedule(&self, actual: bool) -> Result<Schedule, String> {
        let (label, rows, latency) = if actual {
            ("observed", &self.observed, 0)
        } else {
            ("accepted", &self.accepted, self.latency)
        };
        let masked = self.sampled_edges.is_some();
        let fields = if masked { 4 } else { 3 };
        let mut schedule = Schedule::default();
        let mut previous = 0;
        for (i, row) in rows.iter().enumerate() {
            let sequence = i + 1;
            let invalid = || format!("invalid {label} write entry {sequence}");
            if row.len() != fields {
                return Err(invalid());
            }
            let event = row[0].get().parse::<u64>().map_err(|_| invalid())?;
            let index = self
                .edges
                .binary_search(&event)
                .map_err(|_| format!("inactive {label} write event {event}"))?;
            if event < previous || (event == previous && !(masked && actual)) {
                return Err(format!(
                    "duplicate or unordered {label} write event {event}"
                ));
            }
            previous = event;
            let address = row[1].get().parse::<u64>().map_err(|_| invalid())?;
            let mut data = row[2].get().parse::<BigUint>().map_err(|_| invalid())?;
            let mask = if masked {
                row[3].get().parse::<BigUint>().map_err(|_| invalid())?
            } else {
                BigUint::ZERO
            };
            if address >= self.depth || data.bits() > self.width || mask.bits() > self.width {
                return Err(format!(
                    "{label} write outside port width or memory at event {event}"
                ));
            }
            if masked {
                if mask.is_zero() {
                    schedule.zero_masks += 1;
                    if actual {
                        continue;
                    }
                }
                data &= &mask;
                schedule.bits += mask.count_ones();
            }
            // A zero-mask request keeps its sequence number but needs no landing edge.
            let Some(&edge) = index.checked_add(latency).and_then(|j| self.edges.get(j)) else {
                if masked && mask.is_zero() {
                    continue;
                }
                return Err(format!("missing observation edge for event {event}"));
            };
            schedule.by_edge.entry(edge).or_default().push(Write {
                sequence,
                event,
                address,
                data,
                mask,
            });
        }
        Ok(schedule)
    }
}

fn whole_difference(expected: Option<&Write>, observed: Option<&Write>) -> Option<Value> {
    let kind = match (expected, observed) {
        (None, None) => return None,
        (None, Some(_)) => "unexpected",
        (Some(_), None) => "missing",
        (Some(a), Some(b)) if a.address == b.address && a.data == b.data => return None,
        _ => "mismatch",
    };
    Some(json!({
        "kind": kind,
        "expected": expected.map(Write::word),
        "observed": observed.map(Write::word)
    }))
}

fn masked_difference(expected: Option<&Write>, rows: &[Write]) -> Option<Value> {
    let empty = BigUint::ZERO;
    let mask = expected.map_or(&empty, |w| &w.mask);
    let mut seen = BigUint::ZERO;
    let mut duplicate = BigUint::ZERO;
    let mut wrong_address = BigUint::ZERO;
    let mut wrong_data = BigUint::ZERO;
    for row in rows {
        if let Some(want) = expected {
            if row.address != want.address {
                wrong_address |= &row.mask;
                continue;
            }
            wrong_data |= (&row.data ^ &want.data) & &row.mask & mask;
        }
        duplicate |= &seen & &row.mask;
        seen |= &row.mask;
    }
    let common = &seen & mask;
    let missing = mask ^ &common;
    let extra = &seen ^ common;
    let kind = if mask.is_zero() && !rows.is_empty() {
        "unexpected"
    } else if !mask.is_zero() && rows.is_empty() {
        "missing"
    } else if !wrong_address.is_zero() {
        "address"
    } else if !duplicate.is_zero() {
        "duplicate"
    } else if !missing.is_zero() || !extra.is_zero() {
        "mask"
    } else if !wrong_data.is_zero() {
        "data"
    } else {
        return None;
    };
    Some(json!({
        "kind": kind,
        "sequence": expected.map(|w| w.sequence),
        "expected": expected.map(Write::masked),
        "observed": rows.iter().map(Write::masked).collect::<Vec<_>>(),
        "missing": number(&missing),
        "extra": number(&extra),
        "duplicate": number(&duplicate),
        "wrong_data": number(&wrong_data),
        "wrong_address": number(&wrong_address)
    }))
}

pub(super) fn compare(raw: &[u8]) -> Result<Value, String> {
    let contract: Contract = object(raw).map_err(|e| format!("write contract: {e}"))?;
    contract.validate()?;
    let pending = contract.schedule(false)?;
    let actual = contract.schedule(true)?;
    let mut first = Value::Null;
    let mut differences = 0usize;
    for edge in &contract.edges {
        let expected = pending.by_edge.get(edge).map(|writes| &writes[0]);
        let rows = actual.by_edge.get(edge).map_or(&[][..], Vec::as_slice);
        let difference = if contract.sampled_edges.is_some() {
            masked_difference(expected, rows)
        } else {
            whole_difference(expected, rows.first())
        };
        if let Some(mut mismatch) = difference {
            differences += 1;
            if first.is_null() {
                mismatch["event"] = json!(edge);
                mismatch["accepted_at"] = json!(expected.map(|w| w.event));
                first = mismatch;
            }
        }
    }
    let mut report = json!({
        "edges": contract.edges.len(),
        "accepted": contract.accepted.len(),
        "observed": actual.by_edge.len(),
        "latency": contract.latency,
        "differences": differences,
        "first": first,
        "status": if differences == 0 { "matched" } else { "failed" }
    });
    if contract.sampled_edges.is_some() {
        report["zero_masks"] = json!(pending.zero_masks);
        report["fragments"] = json!(contract.observed.len() - actual.zero_masks);
        report["enabled_bits"] = json!(pending.bits);
        report["observed_bits"] = json!(actual.bits);
    }
    if contract.merged == Some(true) {
        // Per-edge agreement cannot prove which logical requests were coalesced.
        report["status"] = json!("incomplete");
        report["reason"] = json!("merged_updates");
        report["sampled"] = json!([contract.edges.first(), contract.edges.last()]);
        report["coverage"] = Value::Array(
            actual
                .by_edge
                .values()
                .flatten()
                .map(|w| json!([w.event, w.address, number(&w.mask)]))
                .collect(),
        );
    }
    Ok(report)
}
