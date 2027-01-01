//! A bounded native closed-loop testbench. Plans are data, not executable scripts.
mod drive;
mod events;
mod measure;
mod plan;
mod syntax;

use self::{
    measure::{Board, Coverage, SampleAt},
    plan::{Observation, Plan},
};
use super::verify::formal::values;
use crate::{read_source, vectors, DesignArgs, Files};
use num_traits::One;
use serde_json::{json, Map, Value};
use std::process::ExitCode;
use xumi::sim::{Sample, SimulationPlan, Values};

const HELP: &str = "Usage: xumi bench SOURCE (--plan PLAN.toml | --test FILE.xumb) [--shrink | --replay REPORT.json]
       [--engine interpreter|orc] [-P NAME=VALUE] [--lib FILE] [--library-root DIR]
Legacy --plan: synchronous cycles with a first reset. version=2 or --test:
stream explicit clocks and feedback. First tick sets clocks low. A drive
may read prev.PIN; score and cross use in.PIN, before.PIN
and after.PIN. --shrink re-runs the closed loop to reduce a failing prefix.
Replay checks both the original failure and any reduction from local inputs.";

pub(super) struct Bench<'a> {
    schedule: Schedule<'a>,
}

enum Schedule<'a> {
    Cycles(Cycles<'a>),
    Events(events::Run<'a>),
}

struct Cycles<'a> {
    files: &'a Files,
    sim: &'a SimulationPlan,
    plan: Plan,
    orc: bool,
}

struct Outcome {
    status: &'static str,
    steps: usize,
    // This is the failure identity, excluding the renumbered replay step.
    first: Option<Value>,
    trace: Vec<Value>,
    boards: Vec<Board>,
    coverage: Vec<Coverage>,
}

impl Outcome {
    fn report(self, plan: &Plan) -> Value {
        let scores: Map<_, _> = plan
            .scores
            .iter()
            .zip(self.boards)
            .map(|(rule, board)| (rule.name.clone(), board.summary()))
            .collect();
        let crosses: Map<_, _> = plan
            .crosses
            .iter()
            .zip(self.coverage)
            .map(|(rule, state)| (rule.name.clone(), state.summary(rule)))
            .collect();
        let first = self.first.map(|mut error| {
            error["step"] = json!(self.steps);
            error
        });
        let mut report = json!({"status":self.status,"steps":self.steps,
            "scores":scores,"crosses":crosses,"first":first});
        report["trace"] = Value::Array(self.trace);
        report
    }
}

impl<'a> Bench<'a> {
    pub(super) fn bind(
        files: &'a Files,
        build: &'a xumi::project::Build,
        text: &str,
        path: &str,
        orc: bool,
    ) -> Result<Self, String> {
        let sim = build.simulation_plan().map_err(|e| files.diagnostic(e))?;
        let error = |e: String| format!("{path}: E_BENCH: {e}");
        let data = toml::from_str::<toml::Table>(text).map_err(|e| error(e.to_string()))?;
        if data.contains_key("version") {
            return Self::events(files, sim, data, path, orc);
        }
        // Preserve the v1 typed deserializer and its source positions.
        let plan = Plan::bind(text, sim.design()).map_err(error)?;
        Ok(Self {
            schedule: Schedule::Cycles(Cycles {
                files,
                sim,
                plan,
                orc,
            }),
        })
    }

    fn events(
        files: &'a Files,
        sim: &'a SimulationPlan,
        mut data: toml::Table,
        path: &str,
        orc: bool,
    ) -> Result<Self, String> {
        data.entry("seed").or_insert(0.into());
        data.entry("trace").or_insert(false.into());
        let run = events::Run::bind(files, sim, data.into(), orc)
            .map_err(|e| format!("{path}: E_BENCH: {e}"))?;
        Ok(Self {
            schedule: Schedule::Events(run),
        })
    }

    pub(super) fn execute(&self, shrink: bool) -> Result<Value, String> {
        match &self.schedule {
            Schedule::Cycles(run) => run.execute(shrink),
            Schedule::Events(run) => run.execute(shrink),
        }
    }
}

impl Cycles<'_> {
    fn run(&self, selected: &[usize], record: bool) -> Result<Outcome, String> {
        let diagnostic = |e| self.files.diagnostic(e);
        if self.orc {
            #[cfg(feature = "llvm-orc")]
            {
                let mut runner = self.sim.orc().map_err(diagnostic)?;
                return self.drive(selected, record, |pins| runner.step(pins));
            }
            #[cfg(not(feature = "llvm-orc"))]
            return Err("E_TARGET: ORC requires a build with --features llvm-orc".into());
        }
        let mut runner = self.sim.interpreter().map_err(diagnostic)?;
        self.drive(selected, record, |pins| runner.step(pins))
    }

    fn drive(
        &self,
        selected: &[usize],
        record: bool,
        mut sample: impl FnMut(&Values) -> xumi::Result<Sample>,
    ) -> Result<Outcome, String> {
        let plan = &self.plan;
        let mut result = Outcome {
            status: "sampled",
            steps: 0,
            trace: Vec::new(),
            first: None,
            boards: plan.scores.iter().map(|_| Board::default()).collect(),
            coverage: plan.crosses.iter().map(Coverage::new).collect(),
        };
        let mut previous: Option<Observation> = None;
        for &source in selected {
            result.steps += 1;
            let step = result.steps;
            let phase = &plan.phases[plan.rows[source - 1]];
            let inputs = phase.inputs(plan.seed, source, previous.as_ref())?;
            let reset = inputs[&plan.reset].is_one() == plan.active_high;
            if step == 1 && !reset {
                return Err(format!(
                    "E_BENCH: first step requires {}={}",
                    plan.reset,
                    u8::from(plan.active_high)
                ));
            }
            let sample = match sample(&inputs) {
                Ok(row) => row,
                Err(e) if e.code == "E_UNINITIALIZED" => {
                    result.status = "unknown";
                    result.first =
                        Some(json!({"kind":"unknown","code":e.code,"source_step":source,
                        "inputs":values(&inputs),"diagnostic":self.files.diagnostic(e)}));
                    return Ok(result);
                }
                Err(e) => {
                    return Err(format!(
                        "step {step} (source {source}): {}",
                        self.files.diagnostic(e)
                    ))
                }
            };
            if record {
                result.trace.push(
                    json!({"step":step,"source_step":source,"inputs":values(&inputs),
                    "before":sample.before.as_ref().map(values),"after":values(&sample.after)}),
                );
            }
            let row = Observation { inputs, sample };
            if !reset {
                for (cross, hits) in plan.crosses.iter().zip(&mut result.coverage) {
                    hits.observe(cross, &row, step)?;
                }
            }
            for (score, board) in plan.scores.iter().zip(&mut result.boards) {
                if let Some(fault) = board.observe(
                    score,
                    &row,
                    SampleAt {
                        step,
                        source,
                        reset,
                        accept: true,
                        deliver: true,
                        timeout: None,
                    },
                )? {
                    result.first = Some(fault);
                    result.status = "failed";
                    return Ok(result);
                }
            }
            previous = Some(row);
        }
        if result.boards.iter().any(Board::incomplete) {
            result.status = "incomplete";
        } else if result.coverage.iter().any(Coverage::missing)
            || result.boards.iter().any(Board::untriggered)
        {
            result.status = "uncovered";
        }
        Ok(result)
    }

    // Retain the initial reset and original fault row. Recompute every
    // response, including feedback on retained rows; never cut raw vectors.
    fn shrink(&self, mut rows: Vec<usize>, original: &Outcome) -> Result<Value, String> {
        let mut span = rows.len().saturating_sub(2);
        let mut attempts = 0;
        const LIMIT: usize = 128;
        while span > 0 && attempts < LIMIT {
            let mut i = 1;
            while i + span < rows.len() && attempts < LIMIT {
                attempts += 1;
                let mut candidate = rows.clone();
                candidate.drain(i..i + span);
                let reproduces = self
                    .run(&candidate, false)
                    .is_ok_and(|test| test.status == "failed" && test.first == original.first);
                if reproduces {
                    rows = candidate;
                } else {
                    i += span;
                }
            }
            span /= 2;
        }
        let smaller = self.run(&rows, true)?;
        if smaller.first != original.first {
            return Err("E_BENCH: unstable reduction".into());
        }
        let mut report = smaller.report(&self.plan);
        report["attempts"] = json!(attempts);
        report["budget_exhausted"] = json!(attempts == LIMIT);
        Ok(report)
    }

    pub(super) fn execute(&self, shrink: bool) -> Result<Value, String> {
        let mut rows = (1..=self.plan.rows.len()).collect::<Vec<_>>();
        let original = self.run(&rows, true)?;
        let reduced = if shrink && original.status == "failed" {
            rows.truncate(original.steps);
            Some(self.shrink(rows, &original)?)
        } else {
            None
        };
        let mut report = original.report(&self.plan);
        report["format"] = json!("xumi-bench-v1");
        report["engine"] = json!(if self.orc { "orc" } else { "interpreter" });
        report["seed"] = json!(self.plan.seed);
        if let Some(reduced) = reduced {
            report["reduced"] = reduced;
        }
        Ok(report)
    }
}

fn execute(top: String, mut args: impl Iterator<Item = String>) -> Result<Value, String> {
    let mut design = DesignArgs::default();
    let mut plan_path = None;
    let mut engine = None;
    let mut replay = None;
    let mut shrink = false;
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("E_BENCH: missing argument after {arg}"))
        };
        if design.option(&arg, &mut take)? {
            continue;
        }
        match arg.as_str() {
            "--plan" | "--test" if plan_path.is_none() => {
                plan_path = Some((arg == "--test", take()?))
            }
            "--engine" if engine.is_none() => engine = Some(take()?),
            "--shrink" if !shrink && replay.is_none() => shrink = true,
            "--replay" if !shrink && replay.is_none() => replay = Some(take()?),
            _ => return Err(format!("E_BENCH: unknown or conflicting option {arg}")),
        }
    }
    let (script, path) =
        plan_path.ok_or("E_BENCH: expected --plan FILE.toml or --test FILE.xumb")?;
    let orc = vectors::select_engine(engine.as_deref(), true)?;
    let (files, build) = design.snapshot(top)?;
    for notice in build.notices() {
        eprintln!("{notice}");
    }
    let text = read_source(&path)?;
    let bench = if script {
        let data = syntax::parse(&text).map_err(|e| format!("{path}:{e} (E_BENCH)"))?;
        let sim = build.simulation_plan().map_err(|e| files.diagnostic(e))?;
        Bench::events(&files, sim, data, &path, orc)?
    } else {
        Bench::bind(&files, &build, &text, &path, orc)?
    };
    if let Some(saved) = replay {
        let expected = super::contracts::decode_report(&read_source(&saved)?)
            .map_err(|e| format!("{saved}: E_BENCH: {e}"))?;
        if expected["status"] != "failed" {
            return Err("E_BENCH: expected an original failure report".into());
        }
        let mut actual = bench.execute(expected.get("reduced").is_some())?;
        if actual != expected {
            return Err("E_BENCH: first failure or witness did not reproduce".into());
        }
        actual["reproduced"] = json!(true);
        return Ok(actual);
    }
    bench.execute(shrink)
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let top = args.next().ok_or(HELP)?;
    if matches!(top.as_str(), "-h" | "--help") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let report = execute(top, args).unwrap_or_else(|error| json!({"status":"error","error":error}));
    let code = match report["status"].as_str() {
        Some("sampled") => 0,
        Some("failed") if report["reproduced"] == true => 0,
        Some("failed") => 1,
        Some("uncovered" | "incomplete") => 3,
        Some("unknown") => 5,
        _ => 2,
    };
    println!("{report}");
    Ok(ExitCode::from(code))
}
