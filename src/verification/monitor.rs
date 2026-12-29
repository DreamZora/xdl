//! A paused clock gate freezes history and open deadlines. A false
//! "when" prevents new obligations but does not suspend previous ones.
use super::*;
use crate::ir::{Design, Domain};
use crate::sim::{ClockAction, Observed, SamplingClock, Values};
use num_traits::{One, Zero};
use std::collections::VecDeque;

#[derive(Clone)]
enum Word {
    Known(BigUint),
    Unknown,
    Warmup,
}

impl Word {
    fn bit(value: bool) -> Self {
        Self::Known(u8::from(value).into())
    }

    fn boolean(&self) -> Option<bool> {
        match self {
            Self::Known(v) => Some(v.is_one()),
            _ => None,
        }
    }

    fn json(&self) -> Value {
        match self {
            Self::Known(v) => number(v),
            Self::Unknown => Value::Null,
            Self::Warmup => Value::String("warmup".into()),
        }
    }

    fn binary(&self, op: &str, rhs: &Self, sign: Option<usize>) -> Self {
        use Word::*;
        match (self, rhs) {
            (Known(a), Known(b)) => {
                let order = a.cmp(b);
                let order = if sign.is_some_and(|i| a.bit(i as u64) != b.bit(i as u64)) {
                    order.reverse()
                } else {
                    order
                };
                Self::bit(match op {
                    "&" => a.is_one() && b.is_one(),
                    "|" => a.is_one() || b.is_one(),
                    "^" | "!=" => a != b,
                    "==" => a == b,
                    "<" => order.is_lt(),
                    "<=" => order.is_le(),
                    ">" => order.is_gt(),
                    ">=" => order.is_ge(),
                    _ => unreachable!("checked verification operator"),
                })
            }
            (Known(x), _) | (_, Known(x)) if op == "&" && x.is_zero() => Self::bit(false),
            (Known(x), _) | (_, Known(x)) if op == "|" && x.is_one() => Self::bit(true),
            (Warmup, _) | (_, Warmup) => Warmup,
            _ => Unknown,
        }
    }
}

pub(super) fn number(n: &BigUint) -> Value {
    Value::Number(n.to_string().parse().expect("unsigned decimal"))
}

pub(super) enum Source {
    Input(String),
    Probe(String),
}

pub(super) struct Monitor<'a> {
    pub block: &'a Block,
    path: String,
    design: &'a Design,
    domain: &'a Domain,
    taps: Vec<Source>,
    history: Vec<VecDeque<Word>>,
    clock: SamplingClock,
    enabled: usize,
    rules: Vec<State>,
    current: Vec<Word>,
}

struct Sample<'a> {
    monitor: &'a Monitor<'a>,
    row: usize,
    nodes: Vec<Word>,
}

impl<'a> Monitor<'a> {
    pub fn new(
        block: &'a Block,
        path: String,
        design: &'a Design,
        domain: &'a Domain,
        taps: Vec<Source>,
    ) -> Self {
        Self {
            block,
            path,
            design,
            domain,
            taps,
            clock: SamplingClock::default(),
            enabled: 0,
            history: vec![VecDeque::new(); block.signals.len()],
            rules: block.rules.iter().map(|_| State::default()).collect(),
            current: vec![Word::Unknown; block.signals.len()],
        }
    }

    fn clear(&mut self) {
        for past in &mut self.history {
            past.clear();
        }
    }

    pub fn observe(
        &mut self,
        row: usize,
        events: bool,
        inputs: &Values,
        outputs: &Observed,
    ) -> crate::Result<()> {
        let (edge, reset) = if events {
            let (edge, action) = self.clock.advance_with_edge(self.domain, inputs)?;
            (
                edge,
                self.block.reset.is_some() && action == ClockAction::Reset,
            )
        } else {
            (
                true,
                self.block.reset.as_ref().is_some_and(|r| {
                    inputs[self.domain.reset.as_ref().unwrap()].is_one() == r.active_high
                }),
            )
        };
        if reset {
            self.clear();
            for state in &mut self.rules {
                state.counts.resets += usize::from(edge);
                state.counts.reset_cancelled += state.pending.len();
                state.cancel();
            }
            return Ok(());
        }
        if !edge {
            return Ok(());
        }
        for (source, slot) in self.taps.iter().zip(&mut self.current) {
            *slot = match source {
                Source::Input(name) => Word::Known(inputs[name].clone()),
                Source::Probe(name) => outputs
                    .get(name)
                    .and_then(Option::as_ref)
                    .map_or(Word::Unknown, |v| Word::Known(v.clone())),
            };
        }
        let mut nodes: Vec<Word> = Vec::with_capacity(self.block.expressions.len());
        for node in &self.block.expressions {
            nodes.push(match node {
                Node::Literal { value } => Word::Known(value.clone()),
                Node::Read { signal, ago: 0 } => self.current[*signal].clone(),
                Node::Read { signal, ago } => self.history[*signal]
                    .get(ago - 1)
                    .cloned()
                    .unwrap_or(Word::Warmup),
                Node::Not { operand } => match &nodes[*operand] {
                    Word::Known(n) => Word::bit(n.is_zero()),
                    v => v.clone(),
                },
                Node::Binary {
                    operator,
                    left,
                    right,
                    sign_bit,
                } => nodes[*left].binary(operator, &nodes[*right], *sign_bit),
            });
        }
        let guard = |id: Option<usize>, default| id.map_or(Some(default), |i| nodes[i].boolean());
        let control = match (
            guard(self.block.cancel, false),
            guard(self.block.enable, true),
            guard(self.block.require, true),
        ) {
            (Some(true), _, _) => Control::Cancel,
            (Some(false), Some(false), _) => Control::Pause,
            (Some(false), Some(true), Some(true)) => Control::Run,
            (Some(false), Some(true), Some(false)) => Control::Lost,
            _ => Control::Unknown,
        };
        self.enabled += usize::from(matches!(control, Control::Run));
        let mut states = std::mem::take(&mut self.rules);
        let sample = Sample {
            monitor: self,
            row,
            nodes,
        };
        for (rule, state) in self.block.rules.iter().zip(&mut states) {
            match control {
                Control::Run => state.step(&sample, rule),
                Control::Pause => state.counts.paused += 1,
                Control::Cancel => state.cancel(),
                Control::Unknown | Control::Lost => {
                    state.counts.interrupted += state.pending.len();
                    let trigger = state.pending.front().map(|p| p.row);
                    state.pending.clear();
                    if matches!(control, Control::Lost) {
                        state.record(&sample, rule, Status::AssumptionFailed, "require", trigger);
                    } else {
                        state.record(&sample, rule, Status::Unknown, "control", trigger);
                    }
                }
            }
        }
        self.rules = states;
        match control {
            Control::Run => {
                for (i, history) in self.history.iter_mut().enumerate() {
                    let depth = self.block.signals[i].history;
                    if depth > 0 {
                        history.truncate(depth - 1);
                        history.push_front(self.current[i].clone());
                    }
                }
            }
            Control::Pause => (),
            _ => self.clear(),
        }
        Ok(())
    }

    pub fn reports(&self, row: usize) -> impl Iterator<Item = (Status, Value)> + '_ {
        self.block.rules.iter().zip(&self.rules).map(move |(rule, state)| {
            let counts = &state.counts;
            let status = if counts.failures != 0 {
                Status::Failed
            } else if counts.assumption_violations != 0 {
                Status::AssumptionFailed
            } else if counts.unknown != 0 {
                Status::Unknown
            } else if !state.pending.is_empty() {
                Status::Truncated
            } else if rule.kind == PropertyKind::Cover {
                if counts.hits > 0 { Status::Covered } else { Status::Uncovered }
            } else if counts.checked > 0 {
                Status::BoundedPass
            } else if counts.cancelled > 0 {
                Status::Cancelled
            } else {
                Status::Untriggered
            };
            let mut report = json!(counts);
            let fields = json!({
                "instance": self.path, "name": rule.name, "kind": rule.kind, "at": rule.at,
                "source": self.design.source, "phase": self.block.phase, "clock": self.domain.clock,
                "status": status, "pending": state.pending.len(), "first": state.first
            });
            report.as_object_mut().unwrap().extend(fields.as_object().unwrap().clone());
            if status == Status::Truncated {
                report["first"] = self.incident(row, rule, status, "end_of_trace", Some(state.pending[0].row));
            }
            (status, report)
        })
    }

    fn incident(
        &self,
        row: usize,
        rule: &Rule,
        status: Status,
        reason: &str,
        trigger: Option<usize>,
    ) -> Value {
        let values: BTreeMap<_, _> = self
            .block
            .signals
            .iter()
            .zip(&self.current)
            .map(|(s, v)| (&s.name, v.json()))
            .collect();
        json!({
            "instance":self.path, "name":rule.name, "kind":rule.kind,
            "row":row, "phase":self.block.phase, "clock":self.domain.clock,
            "status":status, "reason":reason, "trigger":trigger,
            "source":self.design.source, "at":rule.at, "parameters":parameters(self.design),
            "values":values
        })
    }
}

enum Control {
    Run,
    Pause,
    Cancel,
    Lost,
    Unknown,
}

/// The order ranks aggregate outcomes. Report the earliest actual failure
/// separately, even if a later failure has higher severity.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "snake_case")]
pub(super) enum Status {
    Covered,
    BoundedPass,
    Cancelled,
    Uncovered,
    Untriggered,
    Truncated,
    Unknown,
    AssumptionFailed,
    Failed,
}

#[derive(Default, Serialize)]
struct Counts {
    triggered: usize,
    checked: usize,
    hits: usize,
    failures: usize,
    assumption_violations: usize,
    unknown: usize,
    warmup: usize,
    cancelled: usize,
    reset_cancelled: usize,
    interrupted: usize,
    resets: usize,
    paused: usize,
}

struct Pending {
    row: usize,
    tick: usize,
}

#[derive(Default)]
struct State {
    pending: VecDeque<Pending>,
    last_unknown: Option<usize>,
    first: Option<Value>,
    counts: Counts,
}

impl State {
    fn cancel(&mut self) {
        self.counts.cancelled += self.pending.len();
        self.pending.clear();
    }

    fn record(
        &mut self,
        sample: &Sample<'_>,
        rule: &Rule,
        status: Status,
        reason: &str,
        trigger: Option<usize>,
    ) {
        let counts = &mut self.counts;
        let first_error = counts.failures + counts.assumption_violations == 0;
        match status {
            Status::Failed => counts.failures += 1,
            Status::AssumptionFailed => counts.assumption_violations += 1,
            Status::Unknown => counts.unknown += 1,
            _ => unreachable!(),
        }
        if self.first.is_none() || (first_error && status != Status::Unknown) {
            let mut event = sample
                .monitor
                .incident(sample.row, rule, status, reason, trigger);
            let mut past = BTreeMap::new();
            for (node, word) in sample.monitor.block.expressions.iter().zip(&sample.nodes) {
                if let Node::Read {
                    signal,
                    ago: depth @ 1..,
                } = node
                {
                    let name = &sample.monitor.block.signals[*signal].name;
                    past.insert(format!("past({name}, {depth})"), word.json());
                }
            }
            event["history"] = json!(past);
            self.first = Some(event);
        }
    }

    fn step(&mut self, sample: &Sample<'_>, rule: &Rule) {
        let tick = sample.monitor.enabled;
        let value = &sample.nodes[rule.predicate];
        match rule.when.map(|i| &sample.nodes[i]) {
            Some(Word::Warmup) => self.counts.warmup += 1,
            Some(Word::Unknown) => self.record(sample, rule, Status::Unknown, "when", None),
            Some(Word::Known(n)) if n.is_zero() => (),
            _ if matches!(value, Word::Warmup) => self.counts.warmup += 1,
            _ => {
                self.counts.triggered += 1;
                self.pending.push_back(Pending {
                    row: sample.row,
                    tick,
                });
            }
        }
        if self.pending.is_empty() {
            return;
        }
        // This is a response window, not a FIFO. A high result can satisfy
        // all open windows. It is not evidence of one response per request.
        match value.boolean() {
            Some(true) => {
                self.counts.checked += self.pending.len();
                self.counts.hits += self.pending.len();
                self.pending.clear();
                return;
            }
            None => self.last_unknown = Some(tick),
            Some(false) => (),
        }
        let bound = rule.within.unwrap_or(0);
        while self.pending.front().is_some_and(|p| tick - p.tick >= bound) {
            let p = self.pending.pop_front().unwrap();
            if self.last_unknown.is_some_and(|last| last >= p.tick) {
                self.record(sample, rule, Status::Unknown, "predicate", Some(p.row));
            } else {
                self.counts.checked += 1;
                let status = match rule.kind {
                    PropertyKind::Assert => Status::Failed,
                    PropertyKind::Assume => Status::AssumptionFailed,
                    PropertyKind::Cover => continue,
                };
                let reason = if rule.within.is_some() {
                    "deadline"
                } else {
                    "predicate"
                };
                self.record(sample, rule, status, reason, Some(p.row));
            }
        }
    }
}
