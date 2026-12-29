//! Observe registered offers in the domain declared by their valid output.
use super::replay::{mask, number, unsigned};
use super::temporal::{Done, Drain};
use super::Spec;
use num_bigint::BigUint;
use serde::Serialize;
use serde_json::{json, Value};
use std::collections::{BTreeSet, VecDeque};

pub(super) fn bind(signature: &Value, spec: &Spec, events: bool) -> Result<Value, String> {
    let inputs = &signature["inputs"];
    let outputs = &signature["outputs"];
    let domain = if let Some(domain) = &spec.observe {
        if !spec.fields.is_empty()
            || spec.valid.is_some()
            || spec.ready.is_some()
            || spec.order.is_some()
            || spec.reset_valid.is_some()
        {
            return Err("--observe is for checks without stream pins".into());
        }
        domain.as_str()
    } else {
        let valid = spec.valid.as_ref().ok_or("missing valid output")?;
        outputs[valid]["domain"]
            .as_str()
            .ok_or_else(|| format!("{valid}: expected a valid output with a domain"))?
    };
    let clock = &signature["domains"][domain];
    if !matches!(clock["edge"].as_str(), Some("rising" | "falling")) {
        return Err(format!("{domain}: a single edge is required"));
    }
    if !events && signature["domains"].as_object().unwrap().len() != 1 {
        return Err("multiple domains need explicit clock events".into());
    }
    let pin = |ports: &Value, name: &str, flag: bool| -> Result<u64, String> {
        if ports[name]["domain"] != domain || flag && ports[name]["type"] != "bit" {
            return Err(format!(
                "{name}: expected {} in domain {domain}",
                if flag { "bit" } else { "pin" }
            ));
        }
        Ok(ports[name]["width"].as_u64().unwrap())
    };
    if let Some(valid) = &spec.valid {
        let ready = spec.ready.as_ref().ok_or("missing ready input")?;
        pin(outputs, valid, true)?;
        pin(inputs, ready, true)?;
        if spec.fields.is_empty() {
            return Err("select at least one payload field".into());
        }
        if spec.reset_valid.is_some_and(|v| v > 1) {
            return Err("expected --reset-valid 0|1".into());
        }
        let mut pins = BTreeSet::from([valid]);
        for field in &spec.fields {
            if !pins.insert(field) {
                return Err("duplicate valid or payload field".into());
            }
            pin(outputs, field, false)?;
        }
        if let Some([offer, accept, tag_in, tag_out]) = &spec.order {
            pin(inputs, offer, true)?;
            pin(outputs, accept, true)?;
            if pin(inputs, tag_in, false)? != pin(outputs, tag_out, false)?
                || !spec.fields.contains(tag_out)
                || BTreeSet::from([valid, ready, offer, accept, tag_in, tag_out]).len() != 6
            {
                return Err("order needs distinct pins and matching tags in the payload".into());
            }
        }
    }
    let mut matched = BTreeSet::new();
    for rule in &spec.matches {
        pin(outputs, &rule.valid, true)?;
        pin(outputs, &rule.field, false)?;
        if !matched.insert(&rule.field)
            || spec.matches.iter().any(|m| m.valid == rule.field)
            || !matches!(rule.inactive.as_str(), "zero" | "ignore" | "compare")
        {
            return Err("expected distinct --match VALID compare|zero|ignore FIELD".into());
        }
    }
    if let Some(done) = &spec.completion {
        pin(outputs, &done.field, true)?;
        if !matches!(done.mode.as_str(), "pulse" | "sticky") {
            return Err("expected --completion pulse|sticky FIELD".into());
        }
    }
    if spec.drain == Some(0) {
        return Err("expected a positive edge bound".into());
    }
    let mut reset = clock["reset"].clone();
    if reset.is_null() {
        let clear = spec
            .clear
            .as_ref()
            .ok_or("reset none needs an explicit synchronous --clear input")?;
        pin(inputs, clear, true)?;
        if spec.ready.as_ref() == Some(clear)
            || spec.order.as_ref().is_some_and(|o| o.contains(clear))
        {
            return Err("clear cannot double as a handshake pin".into());
        }
        reset = json!({"mode":"data","signal":clear,"active_high":true,"release_stages":0});
    } else if spec.clear.is_some() || !matches!(reset["mode"].as_str(), Some("sync" | "async_sync"))
    {
        return Err("use a sync or async_sync reset without --clear".into());
    } else if !events && reset["mode"] == "async_sync" {
        return Err("async reset needs explicit events".into());
    }
    Ok(json!({"domain":domain,"clock":clock["clock"],"edge":clock["edge"],"reset":reset}))
}

pub(super) enum Issue {
    Invalid(String),
    Difference(Value),
}

pub(super) struct Point<'a> {
    index: usize,
    edge: usize,
    phase: &'static str,
    row: usize,
    pins: &'a Value,
    out: &'a Value,
    partial: &'a Value,
    expected: &'a Value,
    pub request: &'a Value,
    pub reset: bool,
}

impl Point<'_> {
    pub fn before(&self) -> bool {
        self.phase == "before"
    }

    pub fn invalid(&self, message: &str) -> Issue {
        Issue::Invalid(format!("row {} {}: {message}", self.row, self.phase))
    }

    pub fn difference(&self, rule: &str, field: &str, want: &Value, actual: &Value) -> Issue {
        let mut first = json!({"index":self.index,"edge":self.edge,"phase":self.phase,
            "row":self.row,"rule":rule,"field":field,"expected":want,"actual":actual,
            "inputs":self.pins,"observed":self.out});
        if let Some(bits) = self.partial.get(field) {
            first["bits"] = bits.clone();
        }
        Issue::Difference(first)
    }

    fn known(&self, field: &str) -> Result<&Value, Issue> {
        if self.out[field].is_null() {
            return Err(self.difference("unknown", field, &json!("known"), &Value::Null));
        }
        Ok(&self.out[field])
    }

    pub fn expect(&self, rule: &str, field: &str, want: &Value) -> Result<(), Issue> {
        let actual = self.known(field)?;
        if want != actual {
            return Err(self.difference(rule, field, want, actual));
        }
        Ok(())
    }

    fn bits(&self, field: &str, want: &Value, width: u64) -> Result<(), Issue> {
        let actual = self
            .partial
            .get(field)
            .cloned()
            .unwrap_or_else(|| json!({"value":self.out[field],"known":number(&mask(width))}));
        if *want == actual {
            return Ok(());
        }
        let old = unsigned(&want["known"]).unwrap();
        let new = unsigned(&actual["known"]).unwrap();
        let common = &old & &new;
        let delta = unsigned(&want["value"]).unwrap() ^ unsigned(&actual["value"]).unwrap();
        let mut issue = self.difference("known", field, want, &actual);
        if let Issue::Difference(first) = &mut issue {
            first["masks"] = json!({"lost":number(&(old ^ &common)),"gained":number(&(new ^ &common)),
                "changed":number(&(delta & common))});
        }
        Err(issue)
    }
}

#[derive(Serialize, Default)]
struct Counts {
    hold: usize,
    cancel: usize,
    accepted: usize,
    delivered: usize,
    cancelled_ids: usize,
    reset_checks: usize,
    reference_pins: usize,
    unknown_inactive: usize,
}

#[derive(Default)]
struct Monitor {
    queue: VecDeque<Value>,
    held: Option<Value>,
    counts: Counts,
    done: Done,
    drain: Drain,
}

impl Monitor {
    fn cancel(&mut self, visible: bool) {
        self.counts.cancel += usize::from(visible || !self.queue.is_empty());
        self.counts.cancelled_ids += self.queue.len();
        self.queue.clear();
        self.held = None;
    }

    fn stream(&mut self, p: &Point, spec: &Spec, valid: &str, ready: &str) -> Result<(), Issue> {
        let present = p.known(valid)? == 1;
        for field in &spec.fields {
            if present {
                p.known(field)?;
            } else if p.out[field].is_null() {
                self.counts.unknown_inactive += 1;
            }
        }
        let blocked = present && p.pins[ready] == 0;
        if p.before() && !p.reset && blocked {
            self.counts.hold += 1;
        }
        if p.reset && !p.before() {
            self.counts.reset_checks += 1;
            return p.expect("cancel", valid, &json!(spec.reset_valid.unwrap_or(0)));
        }
        if let Some(held) = &self.held {
            let check = p.expect("hold", valid, &json!(1)).and_then(|_| {
                spec.fields
                    .iter()
                    .try_for_each(|field| p.expect("hold", field, &held["payload"][field]))
            });
            if let Err(mut issue) = check {
                if let Issue::Difference(first) = &mut issue {
                    first["trigger"] = held.clone();
                }
                return Err(issue);
            }
        }
        if let Some([_, _, _, tag_out]) = &spec.order {
            if present {
                p.expect(
                    "unexpected_offer",
                    valid,
                    &json!(u8::from(!self.queue.is_empty())),
                )?;
                p.expect("order", tag_out, &self.queue[0])?;
            }
        }
        if !p.before() {
            return Ok(());
        }
        if p.reset {
            self.cancel(present);
            return Ok(());
        }
        // A simultaneous exchange consumes the old head before appending the new tag.
        if present && !blocked {
            self.counts.delivered += 1;
            self.queue.pop_front();
        }
        if let Some([offer, accept, tag_in, _]) = &spec.order {
            if p.pins[offer] == 1 && p.known(accept)? == 1 {
                self.counts.accepted += 1;
                self.queue.push_back(p.pins[tag_in].clone());
            }
        }
        self.held = blocked.then(|| {
            let mut payload = json!({});
            for field in &spec.fields {
                payload[field] = p.out[field].clone();
            }
            json!({"index":p.index,"edge":p.edge,"payload":payload})
        });
        Ok(())
    }

    fn reference(
        &mut self,
        p: &Point,
        outputs: &Value,
        spec: &Spec,
        armed: bool,
    ) -> Result<(), Issue> {
        let mut scored = BTreeSet::new();
        if armed {
            for m in &spec.matches {
                let active = p.expected[&m.valid]
                    .as_u64()
                    .ok_or_else(|| p.invalid(&format!("expected valid bit {}", m.valid)))?;
                if scored.insert(&m.valid) {
                    self.counts.reference_pins += 1;
                    p.expect("match", &m.valid, &json!(active))?;
                }
                scored.insert(&m.field);
                if active == 0 && m.inactive == "ignore" {
                    continue;
                }
                self.counts.reference_pins += 1;
                if active == 0 && m.inactive == "zero" {
                    p.expect("match.inactive", &m.field, &json!(0))?;
                } else {
                    let want = &p.expected[&m.field];
                    if !want.is_number() {
                        return Err(p.invalid(&format!("expected known value for {}", m.field)));
                    }
                    p.expect("match", &m.field, want)?;
                }
            }
        }
        if let Some(expected) = p.expected.as_object() {
            for (field, want) in expected {
                if scored.contains(field) {
                    continue;
                }
                self.counts.reference_pins += 1;
                if want.is_object() {
                    p.bits(field, want, outputs[field]["width"].as_u64().unwrap())?;
                } else if p.out[field] != *want {
                    return Err(p.difference("reference", field, want, &p.out[field]));
                }
            }
        }
        Ok(())
    }

    fn observe(
        &mut self,
        p: &Point,
        outputs: &Value,
        spec: &Spec,
        armed: bool,
    ) -> Result<(), Issue> {
        if armed {
            if let (Some(valid), Some(ready)) = (&spec.valid, &spec.ready) {
                self.stream(p, spec, valid, ready)?;
            }
            if let Some(done) = &spec.completion {
                self.done.step(p, done)?;
            }
            if let Some(bound) = spec.drain {
                self.drain.step(p, bound)?;
            }
        }
        if p.before() && p.index != p.row {
            return Ok(()); // Already compared the previous event.
        }
        self.reference(p, outputs, spec, armed)
    }

    fn report(&self, spec: &Spec, first: Value) -> Value {
        let mut missing = vec![];
        if spec.valid.is_some() {
            if self.counts.hold == 0 {
                missing.push("hold");
            }
            if self.counts.cancel == 0 {
                missing.push("cancel");
            }
        } else if spec.completion.is_none()
            && spec.drain.is_none()
            && self.counts.reference_pins == 0
        {
            missing.push("reference");
        }
        if spec.completion.is_some() && self.done.triggers == 0 {
            missing.push("completion");
        }
        if spec.drain.is_some() && self.drain.drains == 0 {
            missing.push("drain");
        }
        let status = if first["rule"] == "unknown" {
            "unknown"
        } else if !first.is_null() {
            "failed"
        } else if self.held.is_some()
            || !self.queue.is_empty()
            || self.drain.pending != BigUint::ZERO
        {
            "incomplete"
        } else if !missing.is_empty() {
            "uncovered"
        } else {
            "sampled"
        };
        let mut counts = json!(self.counts);
        if spec.order.is_none() {
            counts["accepted"] = Value::Null;
            counts["cancelled_ids"] = Value::Null;
        }
        if spec.completion.is_some() {
            counts["completions"] = json!(self.done.triggers);
        }
        let mut result = json!({"status":status,"counts":counts,"missing":missing,"first":first,
            "open_hold":self.held.is_some(),"pending_ids":spec.order.as_ref().map(|_|self.queue.len())});
        if let Some(bound) = spec.drain {
            result["drain"] = self.drain.report(bound);
        }
        result
    }
}

pub(super) fn inspect(
    signature: &Value,
    spec: &Spec,
    binding: &Value,
    events: bool,
    requests: &[Value],
    trace: &[Value],
) -> Result<Value, String> {
    let clock = binding["clock"].as_str().unwrap();
    let rising = u8::from(binding["edge"] == "rising");
    let reset = &binding["reset"];
    let signal = reset["signal"].as_str().unwrap();
    let asynchronous = reset["mode"] == "async_sync";
    let active_high = u8::from(reset["active_high"] == true);
    let data: Vec<_> = signature["inputs"]
        .as_object()
        .unwrap()
        .iter()
        .filter(|(_, port)| port["type"] != "clock")
        .map(|(name, _)| name)
        .collect();
    let setup = events && spec.observe.is_none();
    let mut monitor = Monitor::default();
    let mut phases = json!({"after":0,"before":0,"between":0,"asynchronous":0});
    let (mut edges, mut release, mut rows) = (0, 0, 0);
    let mut initialized = false;
    let mut first = Value::Null;
    'timeline: for (i, request) in requests.iter().enumerate() {
        rows = i + 1;
        let pins = &request["inputs"];
        let prior = &requests[i.saturating_sub(1)]["inputs"];
        let active = pins[signal] == active_high;
        let tick = !events || i != 0 && prior[clock] != pins[clock] && pins[clock] == rising;
        edges += usize::from(tick);
        let immediate = asynchronous && active;
        if !tick && (request.get("trigger").is_some() || request.get("drain").is_some()) {
            return Err(format!(
                "row {rows}: completion and drain need a selected edge"
            ));
        }
        let before = tick && initialized && !immediate;
        let phase = if immediate {
            release = reset["release_stages"].as_u64().unwrap();
            if initialized {
                if let Some(valid) = &spec.valid {
                    monitor.cancel(trace[i - 1]["after"][valid] == 1);
                }
            }
            initialized = true;
            "asynchronous"
        } else if tick {
            if !initialized && !active {
                return Err("first sampled edge must establish reset".into());
            }
            if before && setup && data.iter().any(|name| prior[*name] != pins[*name]) {
                return Err(format!(
                    "event {rows}: need stable non-clock pins before edge"
                ));
            }
            initialized = true;
            "after"
        } else {
            "between"
        };
        if !before && request.get("before").is_some() {
            return Err(format!("row {rows}: no before observation"));
        }
        // Stream prefixes identify the previous setup event. --observe instead
        // samples the settled current inputs immediately before the joint commit.
        for pre in [true, false] {
            if pre && !before {
                continue;
            }
            let at = i - usize::from(pre && setup);
            let phase = if pre { "before" } else { phase };
            if initialized {
                phases[phase] = json!(phases[phase].as_u64().unwrap() + 1);
            }
            let point = Point {
                index: at + 1,
                edge: edges,
                row: rows,
                phase,
                pins: &requests[at]["inputs"],
                request,
                out: &trace[at][if pre && !setup { "before" } else { "after" }],
                partial: &trace[at][if pre && !setup {
                    "before_partial"
                } else {
                    "partial"
                }],
                expected: &requests[at][if pre && !setup { "before" } else { "expect" }],
                reset: (active && (tick || asynchronous)) || release > 0,
            };
            match monitor.observe(&point, &signature["outputs"], spec, initialized) {
                Ok(()) => {}
                Err(Issue::Invalid(message)) => return Err(message),
                Err(Issue::Difference(diff)) => {
                    first = diff;
                    break 'timeline;
                }
            }
        }
        if tick && release > 0 && !active {
            release -= 1;
        }
    }
    if !initialized && first.is_null() {
        return Err("no reset observation".into());
    }
    let mut result = monitor.report(spec, first);
    result["binding"] = binding.clone();
    result["phases"] = phases;
    result["bound"] = json!({"rows":rows,"edges":edges});
    Ok(result)
}
