//! Structural counts on the expanded graph, before any synthesis or retiming.
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};
use xumi::ir::{Bin, Design, Edge, Id, Op, ReadMode, ResetMode, Role, Signal};
use xumi::project::Build;

// Literal operands impose no stage constraint. Every nonconstant input of a
// join, including a mux select, must have crossed the same number of edges.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Age {
    Literal,
    Edges(usize),
    Unknown,
}

impl Age {
    fn merge(self, rhs: Self) -> Self {
        match (self, rhs) {
            (Self::Literal, other) | (other, Self::Literal) => other,
            _ if self == rhs => self,
            _ => Self::Unknown,
        }
    }
}

enum Step {
    Start(Age),
    Capture(Id),
    Join([Option<Id>; 3]),
}

impl Step {
    fn parents(&self) -> impl Iterator<Item = Id> {
        match *self {
            Self::Start(_) => [None; 3],
            Self::Capture(id) => [Some(id), None, None],
            Self::Join(ids) => ids,
        }
        .into_iter()
        .flatten()
    }

    fn age(&self, ages: &[Option<Age>]) -> Age {
        match *self {
            Self::Start(age) => age,
            Self::Capture(id) => match ages[id] {
                Some(Age::Edges(n)) => Age::Edges(n + 1),
                _ => Age::Unknown,
            },
            Self::Join(_) => self
                .parents()
                .fold(Age::Literal, |acc, id| acc.merge(ages[id].unwrap())),
        }
    }
}

// Inlining has already checked clock-domain compatibility and replaced
// child pins by aliases. Crossings, latches and memories are not pipelines.
fn step(op: &Op, signals: &HashMap<&str, &Signal>, d: &Design) -> Step {
    match op {
        Op::Const(_) => Step::Start(Age::Literal),
        Op::Ref(name) => {
            let pin = signals[name.as_str()];
            match pin.role {
                Role::Input if pin.domain.as_deref() != Some("async") => Step::Start(Age::Edges(0)),
                Role::Let { bind } => Step::Join([Some(bind), None, None]),
                Role::Reg { next, .. }
                    if pin
                        .domain
                        .as_ref()
                        .is_some_and(|key| d.domains[key].edge != Edge::Both) =>
                {
                    Step::Capture(next)
                }
                _ => Step::Start(Age::Unknown),
            }
        }
        Op::Slice { value, .. } | Op::Not(value) => Step::Join([Some(*value), None, None]),
        Op::Binary(_, a, b) => Step::Join([Some(*a), Some(*b), None]),
        Op::Mux(c, a, b) => Step::Join([Some(*c), Some(*a), Some(*b)]),
    }
}

fn paths(d: &Design) -> (usize, usize, Map<String, Value>) {
    let signals: HashMap<_, _> = d.signals.iter().map(|s| (s.name.as_str(), s)).collect();
    let mut ops = 0;
    let mut depths = Vec::with_capacity(d.nodes.len());
    let mut ages = vec![None; d.nodes.len()];
    let mut stack = Vec::new();
    for (id, node) in d.nodes.iter().enumerate() {
        // The execution graph is ordered within each combinational segment.
        let cost = usize::from(!matches!(
            node.op,
            Op::Const(_) | Op::Ref(_) | Op::Slice { .. } | Op::Binary(Bin::Cat, ..)
        ));
        ops += cost;
        let depth = match step(&node.op, &signals, d) {
            Step::Join(inputs) => inputs
                .into_iter()
                .flatten()
                .map(|n| depths[n])
                .max()
                .unwrap(),
            _ => 0,
        };
        depths.push(cost + depth);

        // Following next-state expressions can run forward or hit feedback.
        // Mark active nodes unknown, so a back edge poisons just that cone.
        if ages[id].is_none() {
            stack.push((id, false));
        }
        while let Some((n, done)) = stack.pop() {
            if done {
                ages[n] = Some(step(&d.nodes[n].op, &signals, d).age(&ages));
            } else if ages[n].is_none() {
                ages[n] = Some(Age::Unknown);
                stack.push((n, true));
                stack.extend(
                    step(&d.nodes[n].op, &signals, d)
                        .parents()
                        .map(|p| (p, false)),
                );
            }
        }
    }
    let mut outputs = Map::new();
    for s in &d.signals {
        if let Role::Output { drive } = s.role {
            let latency = match ages[drive] {
                Some(Age::Edges(n)) if d.latch.is_none() => Some(n),
                _ => None,
            };
            outputs.insert(
                s.name.clone(),
                json!({"depth": depths[drive], "latency": latency}),
            );
        }
    }
    (ops, depths.into_iter().max().unwrap_or(0), outputs)
}

pub(super) fn analyze(build: &Build) -> xumi::Result<Value> {
    // Apply the same expansion limits as simulation before counting call sites.
    let d = build.simulation_design()?;
    let mut instances = HashMap::new();
    for symbol in &build.order {
        let count: usize = build.definitions[symbol]
            .design
            .instances
            .iter()
            .map(|call| 1 + instances[&call.definition])
            .sum();
        instances.insert(symbol, count);
    }

    // A single bank fits usize, but a sum of several banks need not.
    let mut ram = 0u128;
    let mut rom = 0u128;
    let mut read = 0u128;
    let mut clocked = HashSet::new();
    for m in &d.memories {
        let bits = (m.width * m.depth) as u128;
        if m.write.is_some() {
            ram += bits;
        } else {
            rom += bits;
        }
        if m.read.mode != ReadMode::Now {
            read += m.width as u128;
            clocked.insert(&m.read.domain);
        }
        if m.write.is_some() || m.read.mode != ReadMode::Now {
            clocked.insert(&m.domain);
        }
    }
    let mut regs = 0u128;
    let mut latch = 0u128;
    let mut sync = 0u128;
    for s in &d.signals {
        match s.role {
            Role::Reg { .. } => regs += s.ty.width() as u128,
            Role::SyncLevel { .. } => sync += 2 * s.ty.width() as u128,
            Role::Released => (),
            Role::Output { .. } if d.latch.is_some() => {
                latch += s.ty.width() as u128;
                continue;
            }
            _ => continue,
        }
        clocked.extend(s.domain.iter());
    }
    let release = clocked
        .iter()
        .filter(|key| d.domains[**key].mode == ResetMode::AsyncSync)
        .count()
        * 2;
    let (logic_ops, comb_depth, outputs) = paths(&d);
    Ok(json!({
        "top":build.top,
        "metrics":{
            "instances": instances[&build.top], "definitions": instances.len(),
            "register_bits": regs, "latch_bits": latch, "synchronizer_bits": sync,
            "reset_release_bits": release, "read_register_bits": read,
            "ram_bits":ram, "rom_bits":rom, "logic_ops":logic_ops, "comb_depth":comb_depth
        },
        "outputs":outputs
    }))
}
