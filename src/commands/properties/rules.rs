use super::*;

/// Stimulus and old state at one logical instant. If both clocks fire there
/// is still only one observation; deliveries must precede new acceptances.
pub(super) struct Sample<'a> {
    pub index: usize,
    pub inputs: &'a Values,
    pub before: &'a Observed,
    pub issue: bool,
    pub receipt: bool,
    pub reset: bool,
}

impl Sample<'_> {
    fn pin(&self, name: &str) -> Result<&BigUint> {
        self.inputs
            .get(name)
            .or_else(|| self.before.get(name)?.as_ref())
            .ok_or_else(|| name.to_string())
    }

    fn high(&self, name: &str) -> Result<bool> {
        Ok(self.pin(name)?.is_one())
    }

    fn active(&self, pin: &Option<String>) -> Result<bool> {
        pin.as_deref()
            .map(|key| self.high(key))
            .transpose()
            .map(Option::unwrap_or_default)
    }

    fn all(&self, names: &[String]) -> Result<bool> {
        // A known zero determines a conjunction, even alongside unknown bits.
        let mut unknown = None;
        for name in names {
            match self.high(name) {
                Ok(false) => return Ok(false),
                Ok(true) => (),
                Err(key) => unknown = Some(key),
            }
        }
        unknown.map_or(Ok(true), Err)
    }

    fn failure(
        &self,
        start: Option<usize>,
        pin: &str,
        expected: Option<&BigUint>,
        actual: Option<&BigUint>,
        reason: &str,
    ) -> Value {
        json!({"sample":self.index,"triggered_at":start,"phase":"before","signal":pin,
            "expected":expected.map(number),"actual":actual.map(number),"reason":reason})
    }
}

struct Saved {
    sample: usize,
    tick: usize,
    data: Vec<BigUint>,
}

#[derive(Default)]
pub(super) struct Monitor {
    tick: usize,
    triggered: usize,
    checked: usize,
    cancelled: usize,
    dropped: usize,
    peak: usize,
    pending: VecDeque<Saved>,
    first_hit: Option<usize>,
    first: Value,
    premise: Value,
}

impl Monitor {
    fn save(&mut self, sample: usize, data: Vec<BigUint>) {
        self.triggered += 1;
        self.pending.push_back(Saved {
            sample,
            tick: self.tick,
            data,
        });
        self.peak = self.peak.max(self.pending.len());
    }

    pub(super) fn sample(&mut self, check: &Check, s: Sample<'_>) {
        if self.first.is_null() && (s.issue || s.receipt || s.reset) {
            if let Err(pin) = self.evaluate(check, &s) {
                self.first =
                    json!({"sample":s.index,"phase":"before","signal":pin,"reason":"unknown"});
            }
        }
    }

    fn evaluate(&mut self, check: &Check, s: &Sample<'_>) -> Result<()> {
        if s.reset || s.active(&check.cancel)? {
            self.cancelled += self.pending.len();
            self.pending.clear();
            return Ok(());
        }
        if let Rule::Response {
            enable: Some(pin), ..
        } = &check.rule
        {
            if !s.high(pin)? {
                self.dropped += self.pending.len();
                self.pending.clear();
                return Ok(());
            }
        }
        if s.active(&check.pause)? {
            return Ok(());
        }
        self.tick += usize::from(s.receipt);
        for name in &check.assumptions {
            if self.premise.is_null() {
                match s.high(name) {
                    Ok(true) => (),
                    Ok(false) => {
                        self.premise = s.failure(
                            Some(s.index),
                            name,
                            Some(&BigUint::one()),
                            Some(&BigUint::ZERO),
                            "assume",
                        )
                    }
                    Err(_) => {
                        self.premise =
                            s.failure(Some(s.index), name, Some(&BigUint::one()), None, "unknown")
                    }
                }
            }
        }
        match &check.rule {
            Rule::Observe => (),
            Rule::Assert { pin, equals } => {
                if s.all(&check.trigger)? {
                    let actual = s.pin(pin)?;
                    self.checked += 1;
                    self.triggered += 1;
                    if actual != equals {
                        self.first =
                            s.failure(Some(s.index), pin, Some(equals), Some(actual), "assert");
                    }
                }
            }
            Rule::Cover(pins) => {
                if s.all(pins)? {
                    self.triggered += 1;
                    self.first_hit.get_or_insert(s.index);
                }
            }
            Rule::Response { pin, within, .. } => {
                if let Some(first) = self.pending.front() {
                    if s.high(pin)? {
                        self.checked += self.pending.len();
                        self.pending.clear();
                    } else if self.tick - first.tick >= *within {
                        self.first = json!({"sample":s.index,"triggered_at":first.sample,"phase":"before",
                            "signal":pin,"expected":1,"actual":0});
                        return Ok(());
                    }
                }
                if s.all(&check.trigger)? {
                    self.save(s.index, vec![]);
                }
            }
            Rule::Past {
                source,
                target,
                cycles,
            } => {
                self.compare(s, *cycles, std::iter::once(target), "past")?;
                if self.first.is_null() && s.all(&check.trigger)? {
                    self.save(s.index, vec![s.pin(source)?.clone()]);
                }
            }
            Rule::Stable {
                valid,
                ready,
                fields,
            } => {
                let payload = std::iter::once(valid).chain(fields);
                self.compare(s, 1, payload.clone(), "stable")?;
                if self.first.is_null() && s.high(valid)? && !s.high(ready)? {
                    let data = payload
                        .map(|key| s.pin(key).cloned())
                        .collect::<Result<_>>()?;
                    self.save(s.index, data);
                }
            }
            Rule::Ordered {
                input,
                output,
                accept,
                deliver,
                within,
            } => {
                if s.receipt {
                    if s.all(deliver)? {
                        let actual = s.pin(output)?;
                        match self.pending.front() {
                            None => {
                                self.first =
                                    s.failure(None, output, None, Some(actual), "unexpected")
                            }
                            Some(head) if &head.data[0] != actual => {
                                self.first = s.failure(
                                    Some(head.sample),
                                    output,
                                    Some(&head.data[0]),
                                    Some(actual),
                                    "order",
                                );
                            }
                            Some(_) => {
                                self.checked += 1;
                                self.pending.pop_front();
                            }
                        }
                    } else if let (Some(head), Some(limit)) = (self.pending.front(), within) {
                        if self.tick - head.tick >= *limit {
                            self.first = s.failure(
                                Some(head.sample),
                                output,
                                Some(&head.data[0]),
                                None,
                                "deadline",
                            );
                        }
                    }
                }
                if self.first.is_null() && s.issue && s.all(accept)? {
                    self.save(s.index, vec![s.pin(input)?.clone()]);
                }
            }
        }
        Ok(())
    }

    fn compare<'a>(
        &mut self,
        s: &Sample<'_>,
        cycles: usize,
        targets: impl Iterator<Item = &'a String>,
        reason: &str,
    ) -> Result<()> {
        if let Some(head) = self
            .pending
            .pop_front_if(|head| self.tick - head.tick == cycles)
        {
            self.checked += 1;
            for (pin, expected) in targets.zip(&head.data) {
                let actual = s.pin(pin)?;
                if expected != actual {
                    self.first =
                        s.failure(Some(head.sample), pin, Some(expected), Some(actual), reason);
                    break;
                }
            }
        }
        Ok(())
    }

    pub(super) fn verdict(self, check: &Check) -> Value {
        let Self {
            first,
            premise,
            triggered,
            checked,
            cancelled,
            pending,
            ..
        } = self;
        let rolling = matches!(check.rule, Rule::Past { .. }) && check.trigger.is_empty();
        let status = if first["reason"] == "unknown" {
            "unknown"
        } else if !first.is_null() {
            "counterexample"
        } else if premise["reason"] == "unknown" {
            "unknown"
        } else if !premise.is_null() {
            "assumption_failed"
        } else if matches!(check.rule, Rule::Observe) {
            "observed"
        } else if !rolling && !pending.is_empty() {
            "pending"
        } else if triggered == 0 {
            "not_triggered"
        } else if matches!(check.rule, Rule::Cover(_)) {
            "covered"
        } else if checked == 0 {
            "unobserved"
        } else {
            "sampled"
        };
        let samples = || pending.iter().map(|row| row.sample).collect::<Vec<_>>();
        let mut report = match &check.rule {
            Rule::Observe => json!({}),
            Rule::Assert { .. } => json!({"checked":checked}),
            Rule::Cover(_) => json!({"hits":triggered,"first_hit":self.first_hit}),
            Rule::Response { .. } => {
                json!({"triggered":triggered,"fulfilled":checked,"cancelled":cancelled,
                "premise_lost":self.dropped,"pending":samples()})
            }
            Rule::Past { .. } if rolling => json!({"triggered":triggered,"checked":checked}),
            Rule::Past { .. } | Rule::Stable { .. } => {
                json!({"triggered":triggered,"checked":checked,
                "cancelled":cancelled,"pending":samples()})
            }
            Rule::Ordered { .. } => {
                json!({"accepted":triggered,"delivered":checked,"peak":self.peak,
                "cancelled":cancelled,"pending":pending.iter().map(|row|number(&row.data[0])).collect::<Vec<_>>()})
            }
        };
        report["status"] = json!(status);
        report["first"] = if first.is_null() && !premise.is_null() {
            premise.clone()
        } else {
            first
        };
        if !check.assumptions.is_empty() {
            report["assumption_failure"] = premise;
        }
        report
    }
}
