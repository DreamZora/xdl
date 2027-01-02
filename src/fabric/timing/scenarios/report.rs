use super::super::{base_port, clock_pin, Arc, Path};
use super::{Analysis, Circuit, ClockPlan, Pass, Scenarios, TimingIr, View, Wiring};
use num_bigint::BigInt;
use num_rational::BigRational as Ps;
use num_traits::{Signed, Zero};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

/// Stable targets in ps. Missing coverage is not a numeric violation; a
/// negative margin is not missing coverage. Both are ineligible for selection.
#[derive(Debug, Default)]
pub struct Objectives {
    pub required: BTreeMap<String, Ps>,
    pub slacks: BTreeMap<String, Ps>,
    pub missing: Vec<String>,
}

fn rational(value: &Value) -> Result<Ps, String> {
    value
        .as_str()
        .and_then(|s| s.parse().ok())
        .ok_or_else(|| format!("invalid timing value {value}"))
}

/// Consume the same evidence that goes into the implementation report.
/// Collapse reconvergent paths only after all individual gaps are recorded.
pub fn objectives(report: &Value) -> Result<Objectives, String> {
    let mut out = Objectives::default();
    let Some(scenarios) = report.get("scenarios") else {
        let paths = report["paths"]
            .as_array()
            .ok_or("missing routed timing paths")?;
        if paths.iter().any(|path| path["class"] != "constant") {
            out.missing.push(
                "no early/late timing scenarios; ideal-clock estimates are not comparable".into(),
            );
        }
        return Ok(out);
    };
    let corners = scenarios["corners"]
        .as_object()
        .filter(|m| !m.is_empty())
        .ok_or("missing timing corners")?;
    for (name, corner) in corners {
        for row in corner["checks"].as_array().ok_or("missing timing checks")? {
            let target = row["target"].as_str().ok_or("missing timing target")?;
            if let Some(issue) = row["missing"].as_str() {
                out.missing.push(format!("{name}: {target}: {issue}"));
            }
            if !row["reference_ps"].is_null() {
                let reference = rational(&row["reference_ps"])?;
                if !reference.is_positive() {
                    return Err(format!("nonpositive reference at {target}"));
                }
                if let Some(old) = out.required.insert(target.into(), reference.clone()) {
                    if old != reference {
                        return Err(format!("inconsistent references at {target}"));
                    }
                }
            }
            if !row["slack_ps"].is_null() {
                if !out.required.contains_key(target) {
                    return Err(format!("missing reference at {target}"));
                }
                let slack = rational(&row["slack_ps"])?;
                let worst = out
                    .slacks
                    .entry(target.into())
                    .or_insert_with(|| slack.clone());
                if slack < *worst {
                    *worst = slack;
                }
            } else if !row["missing"].is_string() {
                return Err(format!("missing margin at {target}"));
            }
        }
    }
    Ok(out)
}

fn ps(value: &Ps) -> Ps {
    value * BigInt::from(1_000_000_000_000u64)
}

fn integer(value: impl Into<BigInt>) -> Ps {
    Ps::from_integer(value.into())
}

fn gap(ir: &TimingIr, name: &str, launch: bool, capture: bool) -> Option<Ps> {
    let wave = &ir.clocks.get(name)?.waveform;
    let high = &wave.fall - &wave.rise;
    Some(ps(&match (launch, capture) {
        (true, false) => high,
        (false, true) => wave.period.seconds() - high,
        _ => wave.period.seconds().clone(),
    }))
}

#[derive(Default)]
pub(super) struct Summary {
    corners: BTreeMap<String, Value>,
    count: usize,
    negative: usize,
    missing: usize,
    worst: Option<(Ps, String, String)>,
}

impl Summary {
    pub(super) fn add(&mut self, name: &str, evidence: Evidence) {
        self.count += evidence.rows.len();
        self.missing += evidence.missing;
        self.negative += evidence.negative;
        let mut domains = Vec::new();
        for ((clock, check), endpoints) in evidence.domains {
            let (worst, target) = endpoints.values().min().unwrap();
            if self.worst.as_ref().is_none_or(|(old, _, _)| worst < old) {
                self.worst = Some((worst.clone(), name.into(), target.clone()));
            }
            let tns: Ps = endpoints
                .values()
                .map(|(value, _)| value)
                .filter(|s| s.is_negative())
                .sum();
            domains.push(json!({"clock": clock,"check":check,"endpoints":endpoints.len(),
                "worst_ps":worst.to_string(),"total_negative_ps":tns.to_string(),"limiting_target":target}));
        }
        self.corners.insert(
            name.into(),
            json!({"checks":evidence.rows,"missing":evidence.missing,
            "negative_slack":evidence.negative,"domains":domains,"routes_ps":evidence.routes}),
        );
    }

    // Rebuild the cross-corner total and worst witness in the original
    // domain order. The old global minimum may belong to a changed corner.
    pub(super) fn retain(&mut self, name: &str, corner: &Value) -> Result<(), String> {
        self.count += corner["checks"]
            .as_array()
            .ok_or("missing saved timing checks")?
            .len();
        self.negative += corner["negative_slack"]
            .as_u64()
            .ok_or("missing saved timing count")? as usize;
        self.missing += corner["missing"]
            .as_u64()
            .ok_or("missing saved coverage count")? as usize;
        for domain in corner["domains"]
            .as_array()
            .ok_or("missing saved timing domains")?
        {
            let worst = rational(&domain["worst_ps"])?;
            if self.worst.as_ref().is_none_or(|(old, _, _)| worst < *old) {
                let target = domain["limiting_target"]
                    .as_str()
                    .ok_or("missing saved limiting target")?;
                self.worst = Some((worst, name.into(), target.into()));
            }
        }
        self.corners.insert(name.into(), corner.clone());
        Ok(())
    }

    pub(super) fn finish(self) -> Value {
        let status = if self.missing > 0 {
            "incomplete"
        } else if self.negative > 0 {
            "violated"
        } else if self.count == 0 {
            "not_applicable"
        } else {
            "met"
        };
        let limiting = self.worst.map(|(value, corner, target)| {
            json!({"slack_ps":value.to_string(),"corner":corner,"target":target})
        });
        json!({"status":status,"reference":"propagated_clock","checks":self.count,"worst_known":limiting,
            "negative_slack":self.negative,"missing":self.missing,"corners":self.corners})
    }
}

// A receiver has one contribution to TNS per check and clock, even when
// two different launch edges require two optimization targets.
type Endpoints = BTreeMap<(String, String), (Ps, String)>;

#[derive(Default)]
pub(super) struct Evidence {
    rows: Vec<Value>,
    missing: usize,
    negative: usize,
    domains: BTreeMap<(String, &'static str), Endpoints>,
    routes: Vec<super::Window>,
}

struct Check<'a> {
    corner: &'a str,
    clock: Option<&'a str>,
    endpoint: &'a str,
    pin: &'a str,
    kind: &'static str,
    launch_rising: bool,
    capture_rising: bool,
    reference: Option<Ps>,
    slack: Option<Ps>,
    missing: BTreeSet<String>,
    details: Value,
}

impl Evidence {
    fn add(&mut self, row: Check<'_>) {
        // Cell name and logical pin are independent of mode, placement,
        // route indices and replication of upstream combinational logic.
        let target = json!([
            row.corner,
            row.clock,
            row.endpoint,
            row.pin,
            row.kind,
            row.launch_rising,
            row.capture_rising
        ])
        .to_string();
        if let Some(slack) = &row.slack {
            self.negative += usize::from(slack.is_negative());
            let worst = self
                .domains
                .entry((row.clock.unwrap().into(), row.kind))
                .or_default()
                .entry((row.endpoint.into(), row.pin.into()))
                .or_insert_with(|| (slack.clone(), target.clone()));
            if slack < &worst.0 {
                *worst = (slack.clone(), target.clone());
            }
        }
        let missing = if row.missing.is_empty() {
            None
        } else {
            self.missing += 1;
            Some(row.missing.into_iter().collect::<Vec<_>>().join("; "))
        };
        self.rows.push(
            json!({"target":target,"clock":row.clock,"endpoint":row.endpoint,
            "pin":row.pin,"check":row.kind,"launch_rising":row.launch_rising,
            "capture_rising":row.capture_rising,"reference_ps":row.reference.map(|p| p.to_string()),
            "slack_ps":row.slack.map(|p| p.to_string()),"missing":missing,"path":row.details}),
        );
    }
}

struct Context<'a> {
    name: &'a str,
    model: &'a Scenarios,
    view: &'a View<'a>,
    circuit: &'a Circuit,
    wiring: &'a Wiring<'a>,
    ir: &'a TimingIr,
    plan: &'a ClockPlan,
}

impl Context<'_> {
    fn pulses(&self, evidence: &mut Evidence) {
        for (&id, path) in &self.view.clocks {
            let route = &self.wiring.routes[id];
            let cell = route.to;
            let clock = self.wiring.clocks.get(&route.net).copied();
            let (_, mode, table) = self.view.cells[cell];
            let endpoint = &self.circuit.cells[cell].name;
            let pin = mode.physical(route.to_pin);
            let minimum = table.and_then(|t| t.pulse.get(pin));
            let widths = [
                (
                    "pulse_high",
                    true,
                    false,
                    path.rise,
                    path.fall,
                    minimum.map(|p| p[0]),
                ),
                (
                    "pulse_low",
                    false,
                    true,
                    path.fall,
                    path.rise,
                    minimum.map(|p| p[1]),
                ),
            ];
            // The state-to-state path is internal to the accumulator and
            // never appears on a data wire. Compare successive rising edges.
            let feedback = mode.accumulates().then(|| {
                (
                    "feedback_period",
                    true,
                    true,
                    path.rise,
                    path.rise,
                    table.and_then(|t| t.feedback_period_ps),
                )
            });
            for (kind, launch_rising, capture_rising, start, end, limit) in
                widths.into_iter().chain(feedback)
            {
                let mut missing = BTreeSet::new();
                let duration =
                    clock.and_then(|name| gap(self.ir, name, launch_rising, capture_rising));
                if duration.is_none() {
                    missing.insert("unconstrained clock".into());
                }
                if start.max.is_none() || end.min.is_none() {
                    missing.insert(format!("missing clock edge on route {id}"));
                }
                if limit.is_none() {
                    let what = if launch_rising == capture_rising {
                        "feedback_period_ps"
                    } else {
                        "pulse requirement"
                    };
                    missing.insert(format!("missing {what} at {endpoint}.{pin}"));
                }
                let reference = if launch_rising == capture_rising {
                    duration.clone()
                } else {
                    Some(integer(self.model.pulse_scale_ps))
                };
                let slack =
                    duration.zip(start.max).zip(end.min).zip(limit).map(
                        |(((width, a), b), min)| width + integer(b) - integer(a) - integer(min),
                    );
                evidence.add(Check {
                    corner: self.name,
                    clock,
                    endpoint,
                    pin: route.to_pin,
                    kind,
                    launch_rising,
                    capture_rising,
                    reference,
                    slack,
                    missing,
                    details: json!({"clock_route":id,"rise_ps":path.rise,
                        "fall_ps":path.fall,"minimum_ps":limit}),
                });
            }
        }
    }

    fn data(&self, path: &Path<'_>, arcs: &[Arc<'_>], early: bool, evidence: &mut Evidence) {
        let from = &self.circuit.cells[path.from];
        let to = &self.circuit.cells[path.to];
        let reset = path.to_pin == "ARST";
        let kind = match (reset, early) {
            (true, false) => "recovery",
            (true, true) => "removal",
            (false, false) => "setup",
            (false, true) => "hold",
        };
        let mut launch_name = path.launch;
        let mut launch_rising = path.launch_rising;
        let mut missing = BTreeSet::new();
        let mut external = Ps::zero();
        for (cell, port_kind) in [(from, "input"), (to, "output")] {
            if cell.kind == port_kind {
                if let Some(release) = self.plan.releases.get(&cell.name).filter(|_| reset) {
                    launch_name = Some(&release.clock);
                    launch_rising = release.rising;
                    external += integer(if early {
                        release.min_ps
                    } else {
                        release.max_ps
                    });
                } else if reset {
                    launch_name = None;
                    missing.insert(format!(
                        "missing asynchronous release budget for {}",
                        cell.name
                    ));
                } else if let Some(io) = self.ir.io.get(base_port(&cell.name)) {
                    external += ps(if early { &io.min } else { &io.max });
                } else {
                    missing.insert(format!("unconstrained {port_kind} {}", cell.name));
                }
            }
        }
        let clock = launch_name.filter(|_| launch_name == path.capture);
        let interval =
            clock.and_then(|name| gap(self.ir, name, launch_rising, path.capture_rising));
        if interval.is_none() {
            missing.insert(
                if launch_name.is_some() && path.capture.is_some() && launch_name != path.capture {
                    "unrelated clocks".into()
                } else {
                    "unconstrained timing reference".into()
                },
            );
        }
        let reference = if early {
            Some(integer(self.model.hold_scale_ps))
        } else {
            interval.clone()
        };
        for &id in &path.routes {
            if self.view.route(id, early).is_none() {
                let side = match (self.view.route(id, !early), early) {
                    (None, _) => "",
                    (_, true) => " (min)",
                    (_, false) => " (max)",
                };
                missing.insert(format!("missing delay on route {id}{side}"));
            }
        }
        let mut segments = Vec::new();
        for &id in &path.arcs {
            let arc = &arcs[id];
            let terminal = matches!(arc.kind, "setup" | "recovery");
            let role = if terminal { kind } else { arc.kind };
            let delay = arc.delay_ps.map(|v| if early && terminal { -v } else { v });
            if delay.is_none() {
                missing.insert(format!(
                    "missing {role} {}.{}->{}",
                    self.circuit.cells[arc.cell].name, arc.from, arc.to
                ));
            }
            let mut segment = json!({"cell":arc.cell,"from":arc.from,"to":arc.to,
                "kind":role,"delay_ps":delay});
            if role == "comb" && delay == Some(0) {
                let owner = self.view.pad_sources[&arc.cell];
                let (name, mode, _) = self.view.cells[owner];
                segment["included_in_tcq"] =
                    json!({"mode":name,"cell":owner,"pin":mode.physical("Q")});
            }
            segments.push(segment);
        }
        let insertion = |index: usize, pin: &str, rising: bool, min: bool| {
            let cell = &self.circuit.cells[index];
            if matches!(cell.kind.as_str(), "input" | "output") {
                return Some(0);
            }
            let clock = clock_pin(cell, pin)?;
            self.view
                .insertion(self.wiring.sinks[index][clock], rising, min)
        };
        let source_pin = self.wiring.routes[path.routes[0]].from_pin;
        let launch = insertion(path.from, source_pin, launch_rising, early);
        let capture = insertion(path.to, path.to_pin, path.capture_rising, !early);
        if launch.is_none() || capture.is_none() {
            missing.insert("missing clock insertion delay".into());
        }
        // The arrival already includes launch insertion and setup (or
        // negative hold). Hold compares against the previous capture edge.
        let slack = interval
            .zip(path.delay_ps)
            .zip(capture)
            .map(|((dt, d), c)| {
                if early {
                    let period = ps(self.ir.clocks[clock.unwrap()].waveform.period.seconds());
                    period - dt + integer(d) + &external - integer(c)
                } else {
                    dt + integer(c) - integer(d) - &external
                }
            });
        evidence.add(Check {
            corner: self.name,
            clock,
            endpoint: &to.name,
            pin: path.to_pin,
            kind,
            launch_rising,
            capture_rising: path.capture_rising,
            reference,
            slack,
            missing,
            details: json!({"class":path.class,"from":path.from,"to":path.to,
                "launch":launch_name,"capture":path.capture,"launch_ps":launch,"capture_ps":capture,
                "release_rising":reset.then(|| to.kind.starts_with("adff_low_")),
                "skew_ps":capture.zip(launch).map(|(c,l)| c-l),
                "external_ps":external.to_string(),"routes":path.routes,"arcs":segments}),
        });
    }
}

pub(super) fn evaluate<'a>(
    name: &'a str,
    model: &'a Scenarios,
    view: &'a View<'a>,
    circuit: &'a Circuit,
    wiring: &'a Wiring<'a>,
    ir: &'a TimingIr,
    plan: &'a ClockPlan,
) -> Result<Evidence, String> {
    let context = Context {
        name,
        model,
        view,
        circuit,
        wiring,
        ir,
        plan,
    };
    let mut evidence = Evidence {
        routes: view.routes.clone(),
        ..Default::default()
    };
    context.pulses(&mut evidence);
    for early in [false, true] {
        let mut analysis = Analysis::new(Pass::Corner(view, early), circuit, wiring);
        analysis.propagate()?;
        for path in analysis.endpoints(ir, BTreeMap::new())? {
            if path.class == "constant" || (path.class == "clock" && super::is_clock(path.to_pin)) {
                continue;
            }
            if path.class == "clock" {
                return Err("clock source used as data without a launch constraint".into());
            }
            context.data(&path, &analysis.arcs, early, &mut evidence);
        }
    }
    Ok(evidence)
}
