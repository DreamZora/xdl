use super::{base_port, Cell, Route, TimingIr};
use crate::timing::IoBudget;
use num_bigint::BigInt;
use num_rational::BigRational;
use num_traits::Signed;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Clone, Copy, Eq, PartialEq, Ord, PartialOrd)]
pub(super) enum Launch<'a> {
    Constant,
    PadClock(&'a str),
    Input(&'a str),
    Clock(&'a str, bool),
}

#[derive(Clone, Copy)]
pub(super) struct Arrival {
    pub from: usize,
    pub delay_ps: Option<i64>,
    pub tail: Option<usize>,
}

// A known path and a missing arc on the same cone must both survive the merge.
// This is a bound on groups, not enumeration of exponentially many paths.
pub(super) type Group<'a> = BTreeMap<(Launch<'a>, bool), Arrival>;

struct Step {
    prev: Option<usize>,
    route: Option<usize>,
    arc: Option<usize>,
}

#[derive(Default)]
pub(super) struct Trace(Vec<Step>);

#[derive(Deserialize, Serialize)]
pub(super) struct Path<'a> {
    pub class: &'a str,
    pub status: &'a str,
    pub from: usize,
    pub to: usize,
    pub to_pin: &'a str,
    pub launch: Option<&'a str>,
    pub capture: Option<&'a str>,
    pub launch_rising: bool,
    pub capture_rising: bool,
    pub delay_ps: Option<i64>,
    budget_ps: Option<String>,
    slack_ps: Option<String>,
    pub routes: Vec<usize>,
    pub arcs: Vec<usize>,
}

struct Reference<'a> {
    clock: Option<&'a str>,
    rising: bool,
    io: Option<&'a IoBudget>,
}

impl<'a> Reference<'a> {
    fn internal(clock: Option<&'a str>, rising: bool) -> Self {
        Self {
            clock,
            rising,
            io: None,
        }
    }

    fn external(ir: &'a TimingIr, pin: &str) -> Self {
        let io = ir.io.get(pin);
        Self {
            clock: io.map(|v| v.clock.as_str()),
            rising: io.is_none_or(|v| v.rising),
            io,
        }
    }

    fn budget(&self, end: &Self, ir: &TimingIr) -> Option<BigRational> {
        let name = self.clock?;
        if name != end.clock? {
            return None;
        }
        let waveform = &ir.clocks.get(name)?.waveform;
        let mut duration = match (self.rising, end.rising) {
            (true, false) => &waveform.fall - &waveform.rise,
            (false, true) => waveform.period.seconds() - &waveform.fall + &waveform.rise,
            _ => waveform.period.seconds().clone(),
        };
        for io in [self.io, end.io].into_iter().flatten() {
            duration -= &io.max;
        }
        Some(duration * BigInt::from(1_000_000_000_000u64))
    }
}

impl Trace {
    pub fn start(&mut self, from: usize, arc: Option<(usize, Option<i64>)>) -> Arrival {
        let (delay_ps, tail) = if let Some((arc, delay)) = arc {
            self.0.push(Step {
                prev: None,
                route: None,
                arc: Some(arc),
            });
            (delay, Some(self.0.len() - 1))
        } else {
            (Some(0), None)
        };
        Arrival {
            from,
            delay_ps,
            tail,
        }
    }

    pub fn step(&mut self, prev: Option<usize>, route: usize, arc: Option<usize>) -> Option<usize> {
        self.0.push(Step {
            prev,
            route: Some(route),
            arc,
        });
        Some(self.0.len() - 1)
    }

    pub fn finish<'a>(
        &self,
        route: &Route<'a>,
        launch: Launch<'a>,
        capture: Option<&'a str>,
        arrival: Arrival,
        cell: &Cell,
        ir: &'a TimingIr,
    ) -> Path<'a> {
        let mut routes = Vec::new();
        let mut arcs = Vec::new();
        let mut cursor = arrival.tail;
        while let Some(id) = cursor {
            let step = &self.0[id];
            routes.extend(step.route);
            arcs.extend(step.arc);
            cursor = step.prev;
        }
        routes.reverse();
        arcs.reverse();
        let start = match launch {
            Launch::Constant => Reference::internal(None, true),
            Launch::Input(port) => Reference::external(ir, port),
            Launch::Clock(name, rising) => Reference::internal(Some(name), rising),
            Launch::PadClock(name) => Reference::internal(Some(name), true),
        };
        let end = if cell.kind == "output" {
            Reference::external(ir, base_port(&cell.name))
        } else {
            let rising = !cell.kind.ends_with("_falling")
                && (!cell.kind.starts_with("ram_fall_") || route.to_pin.starts_with(['R', 'Q']));
            Reference::internal(capture, rising)
        };
        let crossing = start.clock.is_some() && end.clock.is_some() && start.clock != end.clock;
        let class = match launch {
            Launch::PadClock(_) => "clock",
            Launch::Constant => "constant",
            Launch::Input(_) if cell.kind == "output" => "feedthrough",
            Launch::Input(_) => "input",
            Launch::Clock(..) if cell.kind == "output" => "output",
            Launch::Clock(..) if crossing => "cross_clock",
            Launch::Clock(..) => "same_clock",
        };
        let budget = match launch {
            Launch::Constant | Launch::PadClock(_) => None,
            _ => start.budget(&end, ir),
        };
        let slack = budget
            .as_ref()
            .zip(arrival.delay_ps)
            .map(|(b, d)| b - BigInt::from(d));
        let status = match launch {
            Launch::Constant => "constant",
            Launch::PadClock(_) => "clock_route",
            _ if crossing => "cross_clock",
            _ if arrival.delay_ps.is_none() => "missing_delay",
            _ if budget.is_none() => "unconstrained",
            _ if slack.as_ref().is_some_and(Signed::is_negative) => "negative_slack",
            _ => "estimated",
        };
        Path {
            class,
            status,
            from: arrival.from,
            to: route.to,
            to_pin: route.to_pin,
            launch: start.clock,
            capture: end.clock,
            launch_rising: start.rising,
            capture_rising: end.rising,
            delay_ps: arrival.delay_ps,
            budget_ps: budget.map(|v| v.to_string()),
            slack_ps: slack.map(|v| v.to_string()),
            routes,
            arcs,
        }
    }
}
