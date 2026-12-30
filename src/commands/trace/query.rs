use super::{graph::mask, integer, Graph};
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, VecDeque};

#[derive(PartialEq)]
pub(crate) struct Options<'a> {
    pub bit: Option<usize>,
    pub direction: &'a str,
    pub expected: Option<&'a Value>,
    pub actual: Option<&'a Value>,
    pub limit: usize,
    pub history: usize,
    pub edge: Option<&'a str>,
}

impl Default for Options<'_> {
    fn default() -> Self {
        Self {
            bit: None,
            direction: "upstream",
            expected: None,
            actual: None,
            limit: 48,
            history: 1,
            edge: None,
        }
    }
}

pub(super) fn decode(word: &Value, width: usize) -> Result<(BigUint, BigUint), String> {
    let invalid = || format!("expected a canonical {width}-bit value and known mask");
    let unsigned = |v: &Value| {
        v.as_number()
            .and_then(|n| n.to_string().parse::<BigUint>().ok())
            .ok_or_else(invalid)
    };
    let (data, known) = if let Some(bits) = word.as_str().and_then(|s| s.strip_prefix("0b")) {
        if bits.len() != width || bits.bytes().any(|c| !matches!(c, b'0' | b'1' | b'x')) {
            return Err(format!(
                "expected exactly {width} binary digits (0, 1 or x)"
            ));
        }
        let parse = |zeros: u8| {
            let digits: Vec<u8> = bits
                .bytes()
                .map(|c| match c {
                    b'x' => 0,
                    b'0' => zeros,
                    _ => 1,
                })
                .collect();
            BigUint::from_radix_be(&digits, 2).unwrap()
        };
        (parse(0), parse(1))
    } else if word.is_number() {
        (unsigned(word)?, mask(width))
    } else if word.as_object().is_some_and(|m| m.len() == 2) {
        (unsigned(&word["value"])?, unsigned(&word["known"])?)
    } else {
        return Err(invalid());
    };
    if known.bits() > width as u64 || &data & &known != data {
        return Err(invalid());
    }
    Ok((data, known))
}

pub(super) fn selection(
    q: &mut Value,
    width: usize,
    opts: &Options<'_>,
    event: bool,
) -> Result<BigUint, String> {
    let mut bits = match (opts.expected, opts.actual) {
        (None, None) => mask(width),
        (Some(a), Some(b)) if event && (a.is_null() || b.is_null()) => {
            // Whole-port event null is not a measured per-bit difference.
            q["projected_unknown"] = json!(true);
            mask(width)
        }
        (Some(a), Some(b)) => {
            let (x, kx) = decode(a, width)?;
            let (y, ky) = decode(b, width)?;
            let data = (&x ^ &y) & &kx & &ky;
            let known = &kx ^ &ky;
            q["expected"] = json!({"value":integer(&x),"known":integer(&kx)});
            q["actual"] = json!({"value":integer(&y),"known":integer(&ky)});
            q["data_diff"] = json!(format!("{data:#x}"));
            q["known_diff"] = json!(format!("{known:#x}"));
            data | known
        }
        _ => return Err("expected both --expected and --actual".into()),
    };
    if bits.bits() == 0 {
        return Err("no differing bits".into());
    }
    if let Some(bit) = opts.bit {
        if bit >= width || !bits.bit(bit as u64) {
            return Err(format!("bit {bit} out of range or unchanged"));
        }
        bits = BigUint::from(1u8) << bit;
    }
    q["bits"] = json!(format!("{bits:#x}"));
    Ok(bits)
}

#[derive(Clone, Copy)]
struct Point<'a> {
    name: &'a str,
    // None marks the unknown time of a possible memory write.
    sample: Option<usize>,
    before: bool,
    depth: usize,
}

struct Visit<'a> {
    point: Point<'a>,
    bits: BigUint,
    from: Option<(usize, &'static str, Option<&'a Value>)>,
}

impl Graph {
    pub(crate) fn trace(
        &self,
        path: &str,
        sample: usize,
        phase: &str,
        opts: Options<'_>,
    ) -> Result<Value, String> {
        if !(1..=4096).contains(&opts.limit)
            || opts.history > 32
            || sample == 0
            || sample > usize::MAX - 33
        {
            return Err("require limit 1..4096, history 0..32 and positive sample".into());
        }
        if !matches!(phase, "before" | "after")
            || !matches!(opts.direction, "upstream" | "downstream")
        {
            return Err("invalid phase or direction".into());
        }
        let forward = opts.direction == "downstream";
        if let Some(count) = self.events {
            if sample > count || forward {
                return Err(
                    "select an event within the supplied trace and upstream direction".into(),
                );
            }
        } else if self.edge.is_none() && phase == "before" {
            return Err("no before-edge sample in a combinational design".into());
        }
        if opts.edge.is_some() && opts.edge != self.edge.as_deref() {
            return Err(format!(
                "expected edge {:?}, IR edge is {:?}",
                opts.edge, self.edge
            ));
        }
        let path = if path.contains('.') {
            path.to_owned()
        } else {
            format!("{}.{}", self.top, path)
        };
        let info = self
            .info
            .get(&path)
            .ok_or_else(|| format!("unknown signal {path}"))?;
        let mut query = json!({"path":path,"sample":sample,"phase":phase,"edge":self.edge});
        let bits = selection(
            &mut query,
            info["width"].as_u64().unwrap() as usize,
            &opts,
            self.events.is_some(),
        )?;
        let mut queue = VecDeque::from([Visit {
            point: Point {
                name: &path,
                sample: Some(sample),
                before: phase == "before",
                depth: 0,
            },
            bits,
            from: None,
        }]);
        let mut seen = BTreeMap::<_, BigUint>::new();
        let mut rows = Vec::new();
        let mut stopped = BTreeSet::new();
        let links = if forward {
            &self.outgoing
        } else {
            &self.incoming
        };
        while let Some(Visit {
            mut point,
            bits,
            from,
        }) = queue.pop_front()
        {
            let name = point.name;
            let visited = seen
                .entry((name, point.sample, point.before, point.depth))
                .or_default();
            let bits = &bits ^ (&bits & &*visited);
            if bits.bits() == 0 {
                continue;
            }
            if point.sample == Some(0) {
                stopped.insert("initial_state");
                continue;
            }
            if self.events.is_none() && point.sample.unwrap().abs_diff(sample) > opts.history {
                stopped.insert("history");
                continue;
            }
            if rows.len() == opts.limit {
                stopped.insert("limit");
                // Other queued branches may already have reached the history
                // or initial-state boundary. Do not expand any more rows.
                continue;
            }
            *visited |= &bits;
            let id = rows.len();
            let mut row = self.info[name].clone();
            row["id"] = json!(id);
            row["path"] = json!(name);
            row["sample"] = json!(point.sample);
            row["phase"] =
                json!(point
                    .sample
                    .map(|_| if point.before { "before" } else { "after" }));
            row["bits"] = json!(format!("{bits:#x}"));
            row["parent"] = json!(from.map(|p| p.0));
            row["via"] = json!(from.map(|p| p.1));
            if let Some((_, _, Some(at))) = from {
                row["reference"] = at.clone();
            }
            if self.events.is_some() {
                row["event"] = json!(point.sample);
            }
            rows.push(row);
            let row = &mut rows[id];
            if row["role"] == "read_port" {
                stopped.insert("memory");
                // The age of a possible write is unknown. Users of the read
                // port, however, see its value in the current sample.
                if !forward {
                    point.sample = None;
                }
            } else if row["role"] == "released" {
                stopped.insert("release_chain");
                continue;
            } else if row["role"] == "register" {
                if self.events.is_some() {
                    let (domain, reset_at) = &self.timeline.registers[name];
                    row["domain"] = json!(domain);
                    if let Some(t) = point.sample {
                        let Some(update) =
                            self.timeline.latest(domain, t - usize::from(point.before))
                        else {
                            row.as_object_mut().unwrap().remove("driver");
                            stopped.insert("initial_state");
                            continue;
                        };
                        row["update"] = json!(update);
                        if update.action != "capture" {
                            row["reset_at"] = reset_at.clone();
                            row["reset_value"] = row["reset"]["value"].clone();
                            row.as_object_mut().unwrap().remove("driver");
                            continue;
                        }
                        point.sample = Some(update.event);
                        point.before = true;
                    }
                    if point.depth > opts.history {
                        stopped.insert("history");
                        row.as_object_mut().unwrap().remove("driver");
                        continue;
                    }
                    point.depth += 1;
                } else {
                    let t = point.sample.unwrap();
                    if point.before {
                        row.as_object_mut().unwrap().remove("driver");
                        row.as_object_mut().unwrap().remove("reset");
                        row["state"] = json!("old");
                    }
                    // Only register Q persists between adjacent samples.
                    if forward != point.before {
                        queue.push_back(Visit {
                            point: Point {
                                sample: Some(if forward { t + 1 } else { t - 1 }),
                                before: forward,
                                ..point
                            },
                            bits: bits.clone(),
                            from: Some((id, "old", None)),
                        });
                        if !forward {
                            continue;
                        }
                    }
                }
            }
            if self.events.is_some() && row.get("driver").is_some() {
                row["driver_event"] = json!(point.sample);
            }
            for &index in links.get(name).into_iter().flatten() {
                let link = &self.arcs[index];
                let mut next = point;
                if self.events.is_none() && self.info[&link.target]["role"] == "register" {
                    // D and synchronous controls are sampled before this edge.
                    if forward && !point.before {
                        continue;
                    }
                    next.before = !forward;
                }
                next.name = if forward { &link.target } else { &link.source };
                let projection = link.project(&bits, forward);
                if projection.bits() != 0 {
                    queue.push_back(Visit {
                        point: next,
                        bits: projection,
                        from: Some((id, link.kind, Some(&link.reference))),
                    });
                }
            }
        }
        let mut result = json!({"scope":"static_candidates","direction":opts.direction,"stopped":stopped,"query":query});
        result["rows"] = Value::Array(rows);
        if self.events.is_some() {
            result["active"] = json!(self.timeline.active(sample));
            result["path"] = json!(path);
            result["event"] = json!(sample);
            result["phase"] = json!(phase);
        }
        Ok(result)
    }
}
