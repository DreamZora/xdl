//! Clocked test plans. Drive from the preceding observation, then pass all
//! simultaneous changes to *one* native event. Never step domains separately.
mod bind;
mod reduce;

use super::{
    measure::{Board, Coverage, SampleAt},
    plan::{Pin, Point, Read},
    values, Files,
};
use crate::vectors::{self, Pin as _};
use bind::{Edge, Plan, Segment};
use num_bigint::BigUint;
use serde_json::{json, Map, Value};
use xumi::sim::{EventInterpreter, Observed, SimulationPlan, Values};

pub(super) struct Run<'a> {
    files: &'a Files,
    sim: &'a SimulationPlan,
    plan: Plan,
    orc: bool,
    identity: String,
}

#[derive(Default)]
struct Frame {
    inputs: Values,
    before: Observed,
    after: Observed,
}

impl Read for Frame {
    fn value(&self, pin: &Pin) -> Result<&BigUint, String> {
        match pin.phase {
            Point::Input => Ok(&self.inputs[&pin.name]),
            Point::Before => self.before[&pin.name].as_ref().ok_or_else(|| pin.path()),
            Point::After => self.after[&pin.name].as_ref().ok_or_else(|| pin.path()),
        }
    }
}

fn observed(pins: &Observed) -> Value {
    pins.iter().map(|(k, n)| (k.clone(), n.json())).collect()
}

struct Clock {
    remaining: usize,
    high: bool,
    changed: bool,
}

impl Edge {
    fn fires(self, clocks: &[Clock]) -> bool {
        let clock = &clocks[self.index];
        clock.changed && clock.high == self.rising
    }
}

impl Plan {
    fn advance(&self, clocks: &mut [Clock], pins: &mut Values, phase: &Segment, tick: usize) {
        for (i, (state, (name, cfg))) in clocks.iter_mut().zip(&self.clocks).enumerate() {
            state.changed = false;
            if tick != 0 && !phase.stopped[i] {
                state.remaining -= 1;
                if state.remaining == 0 {
                    state.changed = true;
                    state.high = !state.high;
                    state.remaining = if state.high {
                        cfg.high
                    } else {
                        cfg.period - cfg.high
                    };
                }
            }
            pins.get_mut(name)
                .expect("clock input")
                .set_bit(0, state.high);
        }
    }
}

enum Stop {
    Failed(Value),
    Unknown(String),
    Error(String),
}

impl From<String> for Stop {
    fn from(pin: String) -> Self {
        Self::Unknown(pin)
    }
}

fn check(pin: &Pin, expected: &BigUint, actual: &BigUint) -> Result<(), Stop> {
    if actual != expected {
        return Err(Stop::Failed(json!({"kind":"expect","pin":pin.path(),
            "expected":expected.json(), "actual":actual.json()})));
    }
    Ok(())
}

struct Outcome {
    status: &'static str,
    step: usize,
    first: Option<Value>,
    checks: Vec<usize>,
    boards: Vec<Board>,
    coverage: Vec<Coverage>,
    trace: Option<Vec<Value>>,
}

impl Outcome {
    fn new(plan: &Plan, record: bool) -> Self {
        Self {
            status: "sampled",
            step: 0,
            first: None,
            checks: vec![0; plan.phases.len()],
            boards: plan.scores.iter().map(|_| Board::default()).collect(),
            coverage: plan.crosses.iter().map(|(_, c)| Coverage::new(c)).collect(),
            trace: (record && plan.trace).then(Vec::new),
        }
    }

    fn report(self, plan: &Plan) -> Value {
        let scores: Map<_, _> = plan
            .scores
            .iter()
            .zip(self.boards)
            .map(|(rule, b)| (rule.score.name.clone(), b.summary()))
            .collect();
        let crosses: Map<_, _> = plan
            .crosses
            .iter()
            .zip(self.coverage)
            .map(|((_, rule), c)| (rule.name.clone(), c.summary(rule)))
            .collect();
        let mut report = json!({"status":self.status,"steps":self.step,"checks":self.checks,
            "scores":scores,"crosses":crosses});
        if let Some(mut fault) = self.first {
            fault["step"] = json!(self.step);
            fault["tick"] = json!(self.step - 1);
            report["first"] = fault;
        } else {
            report["first"] = Value::Null;
        }
        if let Some(trace) = self.trace {
            report["trace"] = Value::Array(trace);
        }
        report
    }

    fn finish(&mut self, plan: &Plan) {
        if self.boards.iter().any(Board::incomplete) {
            self.status = "incomplete";
        } else if self.boards.iter().any(Board::untriggered)
            || self.coverage.iter().any(Coverage::missing)
            || self
                .checks
                .iter()
                .zip(&plan.phases)
                .any(|(n, p)| *n == 0 && p.expect.is_some())
        {
            self.status = "uncovered";
        }
    }

    fn observe(
        &mut self,
        plan: &Plan,
        clocks: &[Clock],
        row: &Frame,
        source: usize,
    ) -> Result<(), Stop> {
        if let Some(trace) = &mut self.trace {
            trace.push(json!({"step":self.step,"tick":self.step-1,"source_step":source,
                "inputs":values(&row.inputs),"before":observed(&row.before),"after":observed(&row.after)}));
        }
        for ((on, rule), cover) in plan.crosses.iter().zip(&mut self.coverage) {
            if on.is_none_or(|edge| edge.fires(clocks)) {
                cover.observe(rule, row, self.step)?;
            }
        }
        let mut outstanding = 0usize;
        for (txn, board) in plan.scores.iter().zip(&mut self.boards) {
            let at = SampleAt {
                step: self.step,
                source,
                reset: false,
                timeout: txn.timeout,
                accept: txn.accept.fires(clocks),
                deliver: txn.deliver.fires(clocks),
            };
            if let Some(fault) = board.observe(&txn.score, row, at)? {
                return Err(Stop::Failed(fault));
            }
            outstanding =
                outstanding.saturating_add(board.pending().saturating_mul(txn.entry_bytes));
            if outstanding > 64 << 20 {
                return Err(Stop::Error("outstanding scoreboards exceed 64 MiB".into()));
            }
        }
        Ok(())
    }
}

struct Session<'a> {
    sim: EventInterpreter<'a>,
    clocks: Vec<Clock>,
    frame: Frame,
    outcome: Outcome,
}

impl Session<'_> {
    fn tick(&mut self, run: &Run<'_>, i: usize, source: usize, start: bool) -> Result<bool, Stop> {
        let plan = &run.plan;
        let phase = &plan.phases[i];
        let result = &mut self.outcome;
        let tick = result.step;
        result.step += 1;
        if start || !phase.fixed {
            let mut inputs =
                phase
                    .drive
                    .inputs(plan.seed, source, (tick > 0).then_some(&self.frame))?;
            for (name, _) in &plan.clocks {
                inputs.insert(name.clone(), BigUint::ZERO);
            }
            self.frame.inputs = inputs;
        }
        plan.advance(&mut self.clocks, &mut self.frame.inputs, phase, tick);
        let selected = phase.on.is_none_or(|e| e.fires(&self.clocks));
        let diagnostic = |e: xumi::Error| {
            let unknown = e.code == "E_UNINITIALIZED";
            let why = run.files.diagnostic(e);
            if unknown {
                Stop::Unknown(why)
            } else {
                Stop::Error(why)
            }
        };
        if let Some(slots) = &phase.slots {
            let outputs = self
                .sim
                .event_slots(&self.frame.inputs)
                .map_err(diagnostic)?;
            if let Some(cond) = phase.expect.as_ref().filter(|_| selected) {
                result.checks[i] += 1;
                for ((pin, expected), slot) in cond.0.iter().zip(slots) {
                    let actual = outputs[*slot].as_ref().ok_or_else(|| pin.path())?;
                    check(pin, expected, actual)?;
                }
            }
            return Ok(false);
        }
        (self.frame.before, self.frame.after) = self
            .sim
            .event_phases(&self.frame.inputs)
            .map_err(diagnostic)?;
        result.observe(plan, &self.clocks, &self.frame, source)?;
        if selected {
            if let Some(cond) = &phase.expect {
                result.checks[i] += 1;
                for (pin, expected) in &cond.0 {
                    check(pin, expected, self.frame.value(pin)?)?;
                }
            }
            if let Some(until) = &phase.until {
                return Ok(until.matches(&self.frame)?);
            }
        }
        Ok(false)
    }
}

impl<'a> Run<'a> {
    pub(super) fn bind(
        files: &'a Files,
        sim: &'a SimulationPlan,
        data: toml::Value,
        orc: bool,
    ) -> Result<Self, String> {
        // Pin declared drives, checks and schedules even when trace output is
        // disabled. Replay still recomputes feedback and all observations.
        let identity =
            crate::commands::digest(serde_json::to_vec(&data).map_err(|e| e.to_string())?);
        let plan = Plan::bind(data, sim.design())?;
        Ok(Self {
            files,
            sim,
            plan,
            orc,
            identity,
        })
    }

    fn run(&self, cuts: &[std::ops::Range<usize>], record: bool) -> Result<Outcome, String> {
        let sim = if self.orc {
            vectors::orc_events(self.sim)
        } else {
            self.sim.event_interpreter()
        }
        .map_err(|e| self.files.diagnostic(e))?;
        let mut session = Session {
            sim,
            clocks: self
                .plan
                .clocks
                .iter()
                .map(|(_, c)| Clock {
                    remaining: c.first,
                    high: false,
                    changed: false,
                })
                .collect(),
            frame: Frame::default(),
            outcome: Outcome::new(&self.plan, record),
        };
        let mut base = 1;
        for (i, phase) in self.plan.phases.iter().enumerate() {
            let mut start = true;
            let mut met = false;
            let mut source = base;
            base += phase.ticks;
            while source < base {
                if let Some(skip) = cuts.iter().find(|c| c.contains(&source)) {
                    source = skip.end;
                    continue;
                }
                match session.tick(self, i, source, start) {
                    Ok(done) => {
                        start = false;
                        if done {
                            met = true;
                            break;
                        }
                    }
                    Err(why) => {
                        let result = &mut session.outcome;
                        let mut error = match why {
                            Stop::Error(e) => {
                                return Err(format!(
                                    "E_BENCH: step {} (source {source}): {e}",
                                    result.step
                                ))
                            }
                            Stop::Failed(fault) => {
                                result.status = "failed";
                                fault
                            }
                            Stop::Unknown(pin) => {
                                result.status = "unknown";
                                json!({"kind":"unknown","code":"E_UNINITIALIZED","diagnostic":pin})
                            }
                        };
                        error["source_step"] = json!(source);
                        error["phase"] = json!(i + 1);
                        result.first = Some(error);
                        return Ok(session.outcome);
                    }
                }
                source += 1;
            }
            if !start && phase.until.is_some() && !met {
                session.outcome.status = "failed";
                session.outcome.first =
                    Some(json!({"kind":"timeout","phase":i+1,"source_step":base-1}));
                return Ok(session.outcome);
            }
        }
        session.outcome.finish(&self.plan);
        Ok(session.outcome)
    }

    pub(super) fn execute(&self, shrink: bool) -> Result<Value, String> {
        let outcome = self.run(&[], true)?;
        let reduced = if shrink && outcome.status == "failed" {
            Some(self.reduce(&outcome)?)
        } else {
            None
        };
        let mut report = outcome.report(&self.plan);
        report["format"] = json!("xumi-bench-v2");
        report["engine"] = json!(if self.orc { "orc" } else { "interpreter" });
        report["seed"] = json!(self.plan.seed);
        report["plan_sha256"] = json!(self.identity);
        if let Some(reduced) = reduced {
            report["reduced"] = reduced;
        }
        Ok(report)
    }
}
