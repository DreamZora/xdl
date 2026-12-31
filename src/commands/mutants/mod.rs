//! Compare a checked design to independent, single-source alternatives.
//! Never treat a compile failure, solver failure, or probe as a public kill.
mod observe;
mod plan;

use super::{digest, verify, wiring};
use crate::{read_source, DesignArgs, Files};
use plan::{Models, Mutation, Plan};
use serde_json::{json, Value};
use std::process::ExitCode;
use std::time::Duration;
use xumi::project::Build;

const FORMAT: &str = "xumi-mutants-v1";
const HELP: &str = "Usage: xumi mutants SOURCE --plan FILE.json [design options]
       [--yosys PATH --depth N] [--timeout SECONDS] [--replay REPORT.json]
Compare each mutant against tests, wiring and logical limits. Additional probes
and optional Yosys SAT may expose missed faults, never increase detections.
Plans contain tests [{name, sim|events|bench|calendar, params?}], optional probes,
wiring and limits, and mutants [{name,file,changes:[[old,new],...]}].
Plan paths are relative to FILE. Design options: -P, --lib, --library,
--library-root, --image. Replay verifies local evidence without running a solver.
Exit: 0 checked/reproduced, 1 missed, 2 invalid request, 3 unresolved.";

struct Options {
    solver: Option<String>,
    depth: usize,
    timeout: Duration,
    replay: Option<Value>,
}

fn read_json(file: &str) -> Result<Value, String> {
    xumi::strict_json(&read_source(file)?).map_err(|e| format!("{file}: {e}"))
}

fn execute(top: String, mut args: impl Iterator<Item = String>) -> Result<Value, String> {
    let mut design = DesignArgs::default();
    let mut plan_path = None;
    let mut solver = None;
    let mut depth = None;
    let mut timeout = None;
    let mut replay = None;
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing value for {arg}"))
        };
        match arg.as_str() {
            "-P" | "--lib" | "--library" | "--library-root" | "--image" => {
                design.option(&arg, &mut take)?;
            }
            "--plan" if plan_path.is_none() => plan_path = Some(take()?),
            "--yosys" if solver.is_none() => solver = Some(take()?),
            "--depth" if depth.is_none() => {
                depth = Some(
                    take()?
                        .parse()
                        .ok()
                        .filter(|n| (2..=4096).contains(n))
                        .ok_or("expected depth in 2..=4096")?,
                );
            }
            "--timeout" if timeout.is_none() => {
                timeout = Some(
                    take()?
                        .parse()
                        .ok()
                        .and_then(|v| Duration::try_from_secs_f64(v).ok())
                        .filter(|d| !d.is_zero())
                        .ok_or("expected positive timeout in seconds")?,
                )
            }
            "--replay" if replay.is_none() => replay = Some(read_json(&take()?)?),
            _ => return Err(format!("unexpected or duplicate argument {arg}")),
        }
    }
    if depth.is_some() && solver.is_none() || replay.is_some() && solver.is_some() {
        return Err("depth requires --yosys; --replay excludes --yosys".into());
    }
    let options = Options {
        solver,
        depth: depth.unwrap_or(8),
        timeout: timeout.unwrap_or(Duration::from_secs(120)),
        replay,
    };
    let plan = Plan::load(top, design, &plan_path.ok_or("expected --plan FILE")?)?;
    if timeout.is_some()
        && options.solver.is_none()
        && !plan
            .tests
            .iter()
            .any(|test| matches!(test.input, observe::Input::Calendar(_)))
    {
        return Err("--timeout requires a calendar or --yosys".into());
    }
    campaign(&plan, &options)
}

fn campaign(plan: &Plan, options: &Options) -> Result<Value, String> {
    if let Some(previous) = &options.replay {
        if previous["format"] != FORMAT || previous["inputs"] != plan.identity {
            return Err("E_STALE: changed design or test inputs".into());
        }
    }

    let original = plan.compile(None)?;
    let reference = check(plan, &original, &original, options.timeout, None)?;
    if !reference["detected_by"].as_array().unwrap().is_empty()
        || !reference["exposed_by"].as_array().unwrap().is_empty()
    {
        return Err(format!(
            "reference failed the checking contract: {reference}"
        ));
    }
    let mut report = json!({"format":FORMAT, "inputs":plan.identity, "reference":reference,
        "detected":[], "missed":[], "unresolved":[], "equivalent":[], "mutants":{}});
    let mut witnesses = 0;
    for edit in &plan.mutants {
        let result = evaluate(plan, &original, edit, options, &report["reference"])
            .map_err(|e| format!("{}: {e}", edit.name))?;
        let group = match result["status"].as_str() {
            Some("missed") => "missed",
            Some("detected") => "detected",
            Some("equivalent") => "equivalent",
            _ => "unresolved",
        };
        if matches!(group, "detected" | "missed") {
            witnesses += 1;
        }
        report[group].as_array_mut().unwrap().push(json!(edit.name));
        report["mutants"][&edit.name] = result;
    }
    report["status"] = json!(if report["missed"] != json!([]) {
        "missed"
    } else if report["unresolved"] != json!([]) {
        "incomplete"
    } else {
        "checked"
    });
    if let Some(saved) = &options.replay {
        if saved != &report || witnesses == 0 {
            return Err("first failure, trigger or reduction did not reproduce".into());
        }
        // Do not return any cached proof or claim to have solved again.
        return Ok(
            json!({"format":FORMAT,"status":"reproduced","witnessed_mutants":witnesses,
            "solver_invoked":false}),
        );
    }
    Ok(report)
}

fn evaluate(
    plan: &Plan,
    reference: &Models,
    edit: &Mutation,
    options: &Options,
    baseline: &Value,
) -> Result<Value, String> {
    let candidate = plan.compile(Some(edit)).and_then(|m| {
        m.check_interface(reference)?;
        Ok(m)
    });
    let next = match candidate {
        Ok(models) => models,
        Err(message) => {
            return Ok(json!({"status":"invalid","error":message,"file":edit.file,
            "detected_by":[], "exposed_by":[]}))
        }
    };
    let mut report = check(plan, reference, &next, options.timeout, Some(baseline))?;
    report["file"] = json!(edit.file);
    if let Some(sat) = options.equivalence(&edit.name, &reference.builds[0], &next.builds[0])? {
        if sat["status"] == "counterexample" {
            report["exposed_by"]
                .as_array_mut()
                .unwrap()
                .push(json!("@sat"));
        }
        report["sat"] = sat;
    }
    report["status"] = json!(classify(&report, next.builds.len() == 1));
    Ok(report)
}

fn classify(report: &Value, one_config: bool) -> &'static str {
    if report["detected_by"] != json!([]) {
        return "detected";
    }
    if report["exposed_by"] != json!([]) {
        return "missed";
    }
    let mut statuses = std::collections::BTreeSet::new();
    for section in ["tests", "probes"] {
        for case in report[section].as_object().unwrap().values() {
            let status = case["status"].as_str().unwrap();
            // A sampled bench with an empty coverage bin does not establish
            // that the bin is unreachable. Only an exhausted calendar can.
            statuses.insert(if status == "uncovered" && case.get("calendar").is_none() {
                "unknown"
            } else {
                status
            });
        }
    }
    if let Some(sat) = report["sat"]["status"].as_str() {
        statuses.insert(sat);
    }
    if statuses.contains("timeout") {
        "timeout"
    } else if statuses.contains("unknown") || statuses.contains("incomplete") {
        "unknown"
    } else if statuses.contains("uncovered") {
        "unreachable"
    } else if statuses.contains("proved") && one_config {
        "equivalent"
    } else if statuses.contains("bounded") {
        "bounded"
    } else {
        "unknown"
    }
}

fn check(
    plan: &Plan,
    reference: &Models,
    target: &Models,
    timeout: Duration,
    baseline: Option<&Value>,
) -> Result<Value, String> {
    let root = &target.builds[0];
    let mut detected = Vec::new();
    let mut exposed = Vec::new();
    let mut result = json!({"tests":{}, "probes":{}});
    if let Some((path, spec)) = &plan.wiring {
        let build = target.wiring.as_ref().unwrap_or(root);
        result["wiring"] = match wiring::review(build.clone(), spec.clone(), path) {
            Ok((summary, _)) => summary,
            Err(e) => {
                detected.push("@wiring");
                json!({"status":"failed","message":e})
            }
        };
    }
    if !plan.limits.is_empty() {
        let mut diff = crate::diff::compare(&reference.builds[0], root)?;
        let metrics = diff["new"]["metrics"].take();
        let mut violations = Vec::new();
        for (key, max) in &plan.limits {
            let value = metrics[key]
                .as_u64()
                .ok_or_else(|| format!("unknown diff metric {key}"))?;
            if value > *max {
                violations.push(json!({"metric":key,"max":max,"actual":value}));
            }
        }
        if !violations.is_empty() {
            detected.push("@budget");
        }
        result["budget"] = json!({"basis":"logical_ir","metrics":metrics,"violations":violations});
    }
    for test in &plan.tests {
        let section = if test.probe { "probes" } else { "tests" };
        // If the reference could not execute a check, the mutant cannot
        // receive detection credit for failing that check.
        if let Some(base) = baseline {
            let prior = &base[section][&test.name];
            if !matches!(
                prior["status"].as_str(),
                Some("passed" | "sampled" | "bounded")
            ) {
                result[section][&test.name] = prior.clone();
                result[section][&test.name]["skipped"] = json!("unresolved_reference");
                continue;
            }
        }
        let record = test
            .run(&plan.files, reference, target, timeout)
            .map_err(|e| format!("{}: {e}", test.path))?;
        if matches!(record["status"].as_str(), Some("failed" | "counterexample")) {
            if test.probe {
                exposed.push(&test.name);
            } else {
                detected.push(&test.name);
            }
        }
        result[section][&test.name] = record;
    }
    result["detected_by"] = json!(detected);
    result["exposed_by"] = json!(exposed);
    Ok(result)
}

impl Options {
    fn equivalence(
        &self,
        name: &str,
        original: &Build,
        mutant: &Build,
    ) -> Result<Option<Value>, String> {
        if let Some(saved) = &self.replay {
            let sat = &saved["mutants"][name]["sat"];
            if sat.is_null() {
                return Ok(None);
            }
            if sat["status"] == "counterexample" {
                let text = sat.to_string();
                let old = verify::replay::run(original, &text)?;
                let new = verify::replay::run(mutant, &text)?;
                if old["status"] != "sampled" || new["reproduced"] != true {
                    return Err("saved SAT witness did not reproduce on both designs".into());
                }
            }
            return Ok(Some(sat.clone()));
        }
        let Some(tool) = &self.solver else {
            return Ok(None);
        };
        match verify::sat::check(
            mutant,
            verify::sat::Reference::Design(original),
            "sv",
            self.depth,
            tool,
            self.timeout,
        ) {
            Ok(result) => Ok(Some(result)),
            Err(e) if e.starts_with("E_TIMEOUT:") => {
                Ok(Some(json!({"status":"timeout","error":e})))
            }
            Err(e) if e.starts_with("E_UNKNOWN:") => {
                Ok(Some(json!({"status":"unknown","error":e})))
            }
            Err(e) => Err(e),
        }
    }
}

pub(super) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let top = args.next().ok_or(HELP)?;
    if matches!(top.as_str(), "--help" | "-h") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let report = execute(top, args)
        .unwrap_or_else(|error| json!({"format":FORMAT,"status":"error","error":error}));
    let code = match report["status"].as_str() {
        Some("checked" | "reproduced") => 0,
        Some("missed") => 1,
        Some("incomplete") => 3,
        _ => 2,
    };
    println!("{report}");
    Ok(ExitCode::from(code))
}
