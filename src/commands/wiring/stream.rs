//! A check is a bounded observation of compiled hardware. Plans also use
//! that check: a recipe name or a requested parameter is never evidence.
mod adapters;
mod probe;

use super::{identifier, location, snapshot, verify, DesignArgs, Snapshot};
use crate::commands::resources;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct End {
    port: String,
    width: usize,
    clock: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Stream {
    from: End,
    to: End,
    reset: String,
    mode: String,
    capacity: usize,
    latency: [usize; 2],
}

impl Stream {
    fn parse(value: Value) -> Result<Self, String> {
        if !value.is_object() || !value["from"].is_object() || !value["to"].is_object() {
            return Err("expected stream with from and to objects".into());
        }
        let spec: Self = serde_json::from_value(value).map_err(|e| format!("stream: {e}"))?;
        let (a, b) = (&spec.from, &spec.to);
        for name in [&a.port, &b.port, &a.clock, &b.clock, &spec.reset] {
            if !identifier(name) {
                return Err(format!("stream: invalid identifier {name:?}"));
            }
        }
        let bad = |msg: &str| format!("stream {} -> {}: {msg}", a.port, b.port);
        if a.port == b.port
            || [&a.port, &b.port, &spec.reset].contains(&&a.clock)
            || [&a.port, &b.port, &spec.reset].contains(&&b.clock)
            || spec.reset == a.port
            || spec.reset == b.port
        {
            return Err(bad("port, clock and reset names must be distinct"));
        }
        if !matches!(spec.mode.as_str(), "sync" | "async_sync") {
            return Err(bad("expected reset mode sync or async_sync"));
        }
        if a.width == 0
            || b.width == 0
            || !a.width.max(b.width).is_multiple_of(a.width.min(b.width))
        {
            return Err(bad(
                "widths must be positive and one must be an integer multiple of the other",
            ));
        }
        if spec.latency[0] > spec.latency[1] {
            return Err(bad("expected latency [min,max]"));
        }
        // Bound the probe's total scheduled words and packed bit volume,
        // before generating candidates or allocating per-transaction storage.
        let (items, transfers) = spec.burst(spec.capacity);
        let work = items
            .saturating_add(transfers)
            .saturating_add(spec.latency[1]);
        if work > 65536 || work.saturating_mul(a.width.max(b.width)) > 64 << 20 {
            return Err(bad(
                "stream probe exceeds 65536 transfers or 64 Mbit workload",
            ));
        }
        Ok(spec)
    }

    fn group(&self) -> usize {
        self.to.width.div_ceil(self.from.width)
    }

    fn burst(&self, minimum: usize) -> (usize, usize) {
        let groups = minimum.max(4).div_ceil(self.group());
        // Complete the last partial group even when the blocked capacity
        // is not a multiple of the ratio. Charge that completion as well.
        let words = groups.saturating_mul(self.group());
        let delivered = groups.saturating_mul(self.from.width.div_ceil(self.to.width));
        (words, delivered)
    }

    fn evaluate(&self, snapshot: &Snapshot) -> Result<Value, String> {
        let probe = probe::measure(self, snapshot)?;
        let build = &snapshot.build;
        let complete;
        let ir = if snapshot.ir["definitions"].is_null() {
            complete = build.dump();
            &complete
        } else {
            &snapshot.ir
        };
        let report = resources::inventory(build, &snapshot.mapping, ir)?;
        Ok(json!({"contract":self, "sampled":probe, "estimate":report["estimate"]}))
    }
}

pub(super) fn check(
    spec: &Value,
    value: Value,
    path: &str,
    snapshot: &Snapshot,
) -> Result<Value, String> {
    let stream = Stream::parse(value)?;
    let top = &snapshot.build.top;
    if spec["top"] != *top {
        return Err(format!("top: expected {}, got {top}", spec["top"]));
    }
    // Links and driver rules remain independent of the traffic probe.
    // A stream-only contract needs no list of internal instances.
    let mut report = if spec.as_object().is_some_and(|obj| obj.len() == 1) {
        json!({"top":top, "sources":snapshot.mapping["sources"]})
    } else {
        verify(spec, path, &snapshot.ir, &snapshot.mapping)?
    };
    report["stream"] = stream.evaluate(snapshot).map_err(|e| {
        format!(
            "{top}.{} -> {top}.{}: {e}",
            stream.from.port, stream.to.port
        )
    })?;
    Ok(report)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    top: String,
    stream: Value,
}

pub(super) fn plan(
    spec: Value,
    choice: Option<&str>,
    design: DesignArgs,
) -> Result<(Value, Vec<String>), String> {
    if !spec.is_object() {
        return Err("expected adapter object with top and stream".into());
    }
    let Request { top, stream } =
        serde_json::from_value(spec).map_err(|e| format!("adapter: {e}"))?;
    if !identifier(&top) {
        return Err(format!("invalid module name {top:?}"));
    }
    let stream = Stream::parse(stream)?;
    let label = format!("{top}.{} -> {top}.{}", stream.from.port, stream.to.port);
    let mut candidates = Vec::new();
    let mut rejected = Vec::new();
    let mut notices = Vec::new();
    for (name, source) in adapters::recipes(&stream, &top).map_err(|e| format!("{label}: {e}"))? {
        if choice.is_some_and(|wanted| wanted != name) {
            continue;
        }
        let evaluate = || {
            let snapshot = snapshot(&format!("{top}.xdl"), Some(&source), design.clone())?;
            let report = stream.evaluate(&snapshot)?;
            Ok::<_, String>((report, snapshot.notices))
        };
        match evaluate() {
            Ok((report, advisory)) => {
                if choice.is_some() {
                    return Ok((Value::String(source), advisory));
                }
                candidates.push(json!({"choice":name,"sampled":report["sampled"],"estimate":report["estimate"]}));
                notices.extend(advisory);
            }
            Err(message) => rejected.push(json!({"choice":name,"reason":message})),
        }
    }
    if candidates.is_empty() {
        let reason = if let Some(name) = choice.filter(|_| rejected.is_empty()) {
            format!("unknown or incompatible choice {name}")
        } else {
            rejected
                .iter()
                .map(|item| format!("{}: {}", item["choice"], item["reason"].as_str().unwrap()))
                .collect::<Vec<_>>()
                .join("; ")
        };
        return Err(format!("{label}: no matching adapter: {reason}"));
    }
    Ok((
        json!({"top":top,"stream":stream,"candidates":candidates,"rejected":rejected}),
        notices,
    ))
}
