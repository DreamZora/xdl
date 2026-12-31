//! Exhaustive bounded checking on finite, explicit event alphabets. There is
//! no solver clock abstraction here: one transition can contain several edges.
mod plan;

use super::formal::values;
use num_bigint::BigUint;
use num_traits::Zero;
use plan::{Event, Plan};
use serde_json::{json, Number, Value};
use std::time::{Duration, Instant};
use xumi::project::Build;
use xumi::sim::{ObservedBits, SimulationPlan, Values};

pub(super) const FORMAT: &str = "xumi-verify-calendar-v1";
const EVENT_BUDGET: usize = 1 << 24;

fn number(x: &BigUint) -> Number {
    x.to_string().parse().expect("unsigned integer")
}

// A definite mismatch on a known bit is conclusive even with other bits
// unresolved. Agreement on only a subset of the requested bits is not.
enum Verdict {
    Pass,
    Unknown(Value),
    Failure(Value),
}

fn compare(
    pin: &str,
    observed: &ObservedBits,
    expected: &BigUint,
    known: &BigUint,
    mask: &BigUint,
    kind: &str,
) -> Verdict {
    let got = &observed[pin];
    let common = &got.known & known & mask;
    let different = (&got.value ^ expected) & &common;
    if different.is_zero() && common == *mask {
        return Verdict::Pass;
    }
    let issue = json!({"kind":kind,"pin":pin,"mask":number(mask),
        "expected":number(expected),"actual":number(&got.value),
        "known":number(&common),"difference":number(&different)});
    if different.is_zero() {
        Verdict::Unknown(issue)
    } else {
        Verdict::Failure(issue)
    }
}

impl Event {
    fn guard(&self, plan: &Plan, inputs: &Values, actual: &ObservedBits) -> Option<bool> {
        let mut known = true;
        for (name, need) in &self.when {
            if let Some(input) = inputs.get(name) {
                if input != need {
                    return Some(false);
                }
            } else {
                let pin = &actual[name];
                if (&pin.known & need) != pin.value {
                    return Some(false);
                }
                known &= pin.known == plan.outputs[name];
            }
        }
        known.then_some(true)
    }

    fn observe(
        &self,
        plan: &Plan,
        prefix: &[Values],
        actual: &ObservedBits,
        reference: Option<&ObservedBits>,
        hits: &mut usize,
    ) -> Verdict {
        let guard = self.guard(plan, prefix.last().unwrap(), actual);
        if !self.checks.is_empty() && guard == Some(true) {
            *hits += 1;
        }
        let mut result = Verdict::Pass;
        if let Some(reference) = reference {
            for (pin, full) in &plan.outputs {
                let expected = &reference[pin];
                match compare(
                    pin,
                    actual,
                    &expected.value,
                    &expected.known,
                    full,
                    "equivalence",
                ) {
                    diff @ Verdict::Failure(_) => return diff,
                    unknown @ Verdict::Unknown(_) => result = unknown,
                    Verdict::Pass => (),
                }
            }
        }
        if self.checks.is_empty() {
            return result;
        }
        match guard {
            None => return Verdict::Unknown(json!({"kind":"guard"})),
            Some(false) => return result,
            Some(true) => (),
        }
        for check in &self.checks {
            match compare(
                &check.name,
                actual,
                check.expected(prefix),
                &check.mask,
                &check.mask,
                "assertion",
            ) {
                diff @ Verdict::Failure(_) => return diff,
                unknown @ Verdict::Unknown(_) => result = unknown,
                Verdict::Pass => (),
            }
        }
        result
    }
}

fn model(plan: &SimulationPlan) -> Value {
    let d = plan.design();
    let domains: Value = d
        .domains
        .iter()
        .map(|(name, dom)| {
            (
                name.clone(),
                json!({
                    "clock":dom.clock,"edge":format!("{:?}",dom.edge),"reset":dom.reset,
                    "active_high":dom.active_high,"reset_mode":format!("{:?}",dom.mode)
                }),
            )
        })
        .collect();
    let memories: Vec<_> = d
        .memories
        .iter()
        .map(|m| {
            json!({
                "path":m.name,"width":m.width,"depth":m.depth,"read":format!("{:?}",m.read.mode),
                "initial":if m.initial.is_some() {"image"} else {"unknown"},
                "image":m.image,"masked":m.write.as_ref().is_some_and(|w|w.mask.is_some())
            })
        })
        .collect();
    json!({"module":d.module,"parameters":d.parameter_values(),"domains":domains,
        "memories":memories,"registers":"unknown until initialized by events"})
}

struct Problem<'a> {
    design: &'a SimulationPlan,
    reference: Option<&'a SimulationPlan>,
    plan: Plan,
}

fn diagnostic(e: xumi::Error) -> String {
    format!(
        "{}: {}:{}:{}: {}",
        e.code,
        e.source.as_deref().unwrap_or("design"),
        e.at.line,
        e.at.column,
        e.message
    )
}

impl<'a> Problem<'a> {
    fn bind(left: &'a Build, right: Option<&'a Build>, calendar: Value) -> Result<Self, String> {
        let design = right
            .unwrap_or(left)
            .simulation_plan()
            .map_err(diagnostic)?;
        let reference = right
            .map(|_| left.simulation_plan())
            .transpose()
            .map_err(diagnostic)?;
        let plan = Plan::bind(
            design.design(),
            reference.map(SimulationPlan::design),
            calendar,
        )?;
        Ok(Self {
            design,
            reference,
            plan,
        })
    }

    // Save only the reference prefix of the selected counterexample. Requiring
    // it to agree at replay avoids mistaking a change to the golden design
    // for a fix in the implementation.
    fn reference_prefix(&self, witness: &Value) -> Result<Value, String> {
        let Some(reference) = self.reference else {
            return Ok(Value::Null);
        };
        let mut sim = reference.event_interpreter().map_err(diagnostic)?;
        let mut rows = Vec::new();
        let inputs = self.plan.inputs(witness["path"].as_u64().unwrap() as usize);
        for frame in inputs
            .iter()
            .take(witness["step"].as_u64().unwrap() as usize)
        {
            match sim.event_bits(frame) {
                Ok(pins) => {
                    let outputs: Value = pins
                        .into_iter()
                        .map(|(name, bits)| {
                            (
                                name,
                                json!({"value":number(&bits.value),"known":number(&bits.known)}),
                            )
                        })
                        .collect();
                    rows.push(outputs);
                }
                Err(error) => {
                    rows.push(json!({"code":error.code,"message":error.message}));
                    break;
                }
            }
        }
        Ok(Value::Array(rows))
    }

    fn solve(&self, path: Option<usize>, limit: usize, timeout: Duration) -> Result<Value, String> {
        let start = Instant::now();
        let plan = &self.plan;
        let Some(paths) = plan
            .paths
            .filter(|n| *n <= EVENT_BUDGET / plan.events.len())
        else {
            return Ok(
                json!({"status":"unknown","reason":"event_budget","budget":EVENT_BUDGET,"examined":0}),
            );
        };
        if paths == 0 {
            return Ok(
                json!({"status":"uncovered","reason":"unsatisfiable_input_assumptions","examined":0}),
            );
        }
        let mut hits = vec![0; plan.events.len()];
        let mut failure = None;
        let mut unresolved = None;
        let mut failed_paths = 0;
        let mut earliest = usize::MAX;
        let mut earliest_x = usize::MAX;
        let range = path.map_or(0..paths, |i| i..i + 1);
        let examined = range.len();
        for ordinal in range {
            let inputs = plan.inputs(ordinal);
            let mut actual = self.design.event_interpreter().map_err(diagnostic)?;
            let mut reference = self
                .reference
                .map(SimulationPlan::event_interpreter)
                .transpose()
                .map_err(diagnostic)?;
            for (index, frame) in inputs.iter().take(limit).enumerate() {
                if start.elapsed() >= timeout {
                    return Ok(
                        json!({"status":"timeout","examined":ordinal,"timeout_seconds":timeout.as_secs_f64()}),
                    );
                }
                let step = index + 1;
                let observation = (|| {
                    let a = actual.event_bits(frame).map_err(|e| ("design", e))?;
                    let b = reference
                        .as_mut()
                        .map(|s| s.event_bits(frame))
                        .transpose()
                        .map_err(|e| ("reference", e))?;
                    Ok::<_, (&str, xumi::Error)>((a, b))
                })();
                let mut stopped = false;
                let verdict = match observation {
                    Ok(_) if step < plan.first => continue,
                    Ok((a, b)) => plan.events[index].observe(
                        plan,
                        &inputs[..step],
                        &a,
                        b.as_ref(),
                        &mut hits[index],
                    ),
                    Err((side, e)) => {
                        stopped = true;
                        let detail = json!({"kind":"transition","side":side,"code":e.code,
                            "message":e.message,"source":e.source,"line":e.at.line,"column":e.at.column});
                        match e.code {
                            "E_RAM_COLLISION" => Verdict::Failure(detail),
                            "E_UNINITIALIZED" => Verdict::Unknown(detail),
                            _ => return Err(diagnostic(e)),
                        }
                    }
                };
                let witness = |mut detail: Value| {
                    detail["step"] = json!(step);
                    detail["path"] = json!(ordinal);
                    detail["inputs"] = inputs[..step].iter().map(values).collect();
                    detail
                };
                match verdict {
                    Verdict::Failure(detail) => {
                        failed_paths += 1;
                        if step < earliest {
                            earliest = step;
                            failure = Some(witness(detail));
                        }
                        break;
                    }
                    Verdict::Unknown(detail) if step < earliest_x => {
                        earliest_x = step;
                        unresolved = Some(witness(detail));
                    }
                    _ => (),
                }
                if stopped {
                    break;
                }
            }
        }
        let activations: Value = plan
            .events
            .iter()
            .take(limit)
            .enumerate()
            .filter(|(_, e)| !e.checks.is_empty())
            .map(|(i, _)| ((i + 1).to_string(), json!(hits[i])))
            .collect();
        let status = if failure.is_some() {
            "counterexample"
        } else if unresolved.is_some() {
            "unknown"
        } else if activations.as_object().unwrap().values().any(|n| n == 0) {
            "uncovered"
        } else if path.is_some() || paths == 1 {
            "sampled"
        } else {
            "bounded"
        };
        Ok(
            json!({"status":status,"examined":examined,"failed_paths":failed_paths,
           "activations":activations,"witness":failure,"unresolved":unresolved}),
        )
    }
}

pub(super) fn check(
    left: &Build,
    right: Option<&Build>,
    path: &str,
    timeout: Duration,
) -> Result<Value, String> {
    let raw = xumi::strict_json(&crate::read_source(path)?)
        .map_err(|e| format!("E_VERIFY: {path}: {e}"))?;
    check_input(left, right, raw, timeout)
}

pub(in crate::commands) fn check_input(
    left: &Build,
    right: Option<&Build>,
    raw: Value,
    timeout: Duration,
) -> Result<Value, String> {
    let problem = Problem::bind(left, right, raw.clone())?;
    let last = problem.plan.events.len();
    let mut report = problem.solve(None, last, timeout)?;
    if report["status"] == "counterexample" {
        report["reference_prefix"] = problem.reference_prefix(&report["witness"])?;
    }
    report["format"] = json!(FORMAT);
    report["engine"] = json!("event_interpreter");
    report["reference"] = json!(problem.reference.map(model));
    report["design"] = model(problem.design);
    report["first"] = json!(problem.plan.first);
    report["last"] = json!(last);
    report["phase"] = json!("after");
    report["paths"] = json!(problem.plan.paths);
    report["calendar"] = raw;
    Ok(report)
}

pub(super) fn replay(
    left: &Build,
    right: Option<&Build>,
    mut report: Value,
) -> Result<Value, String> {
    let invalid = "E_VERIFY: incompatible or incomplete calendar counterexample";
    if report["status"] != "counterexample"
        || report["phase"] != "after"
        || report.get("reference").ok_or(invalid)?.is_null() != right.is_none()
    {
        return Err(invalid.into());
    }
    let problem = Problem::bind(left, right, report["calendar"].take())?;
    let witness = &report["witness"];
    let path = witness["path"].as_u64().ok_or(invalid)? as usize;
    let step = witness["step"].as_u64().ok_or(invalid)? as usize;
    let plan = &problem.plan;
    let paths = plan.paths.ok_or(invalid)?;
    if problem.design.design().module != report["design"]["module"]
        || problem
            .reference
            .is_some_and(|r| report["reference"] != model(r))
        || report["first"] != plan.first
        || report["last"] != plan.events.len()
        || report["paths"] != paths
        || path >= paths
        || !(1..=plan.events.len()).contains(&step)
        || witness["inputs"] != Value::Array(plan.inputs(path)[..step].iter().map(values).collect())
    {
        return Err(invalid.into());
    }
    if report.get("reference_prefix").ok_or(invalid)? != &problem.reference_prefix(witness)? {
        return Err("E_VERIFY: reference changed on the saved prefix".into());
    }
    let mut result = problem.solve(Some(path), step, Duration::from_secs(120))?;
    let reproduced = result["witness"] == *witness;
    if result["status"] == "counterexample" {
        result["status"] = json!("failed");
    }
    result["reproduced"] = json!(reproduced);
    result["steps"] = json!(step);
    result["engine"] = json!("event_interpreter");
    Ok(result)
}
