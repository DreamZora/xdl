//! Explain what a saved implementation selected. No file referenced inside a
//! report is opened; no candidate is regenerated, scored or promoted.
use crate::commands::contracts::decode_report;
use crate::commands::device::disabled_switches;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{collections::BTreeMap, fs, path::Path};
use xumi::fabric::profile::{Profile, REVISION};

const REJECTION: &str = "E_IMPLEMENT: no eligible candidate: ";

#[derive(Deserialize, Serialize)]
#[serde(untagged)]
enum Switch {
    Named(String),
    Legacy(u32, usize),
}

#[derive(Deserialize)]
struct Placement(String, Vec<String>, Vec<(usize, Vec<Switch>)>);

fn choice(row: &Value) -> Result<Value, String> {
    let key = row["key"].as_str().ok_or("missing physical key")?;
    let Placement(mapping, sites, routes) =
        serde_json::from_str(key).map_err(|e| format!("invalid physical key: {e}"))?;
    let mut result = json!({"mapping":mapping,"sites":sites,"routes":routes});
    for field in [
        "occupied",
        "area",
        "timing",
        "peak",
        "score",
        "limiting_pool",
        "limiting_endpoint",
        "worst_slack_ps",
        "rejected",
    ] {
        result[field] = row
            .get(field)
            .ok_or_else(|| format!("missing candidate {field}"))?
            .clone();
    }
    if let Some(channels) = row.get("channels") {
        result["channels"] = channels.clone();
    }
    if let Some(endpoint) = row["limiting_endpoint"].as_str() {
        result["limiting_slack_ps"] = row["slack_ps"][endpoint].clone();
    }
    Ok(result)
}

// Labels follow the recorded policy revision. The exact numbers come from
// the producer; re-ranking a shortened or failed set would change the answer.
fn criteria(profile: Profile, timing: bool) -> &'static [&'static str] {
    if !timing {
        return &["area"];
    }
    match profile {
        Profile::Area1 => &["2*area + timing"],
        Profile::Area2 => &["4*area + timing"],
        Profile::Area3 => &["area", "timing"],
        Profile::Balanced1 => &["area + timing"],
        Profile::Balanced2 => &["area^2 + timing^2"],
        Profile::Balanced3 => &["max(area,timing)", "area + timing"],
        Profile::Timing1 => &["area + 2*timing"],
        Profile::Timing2 => &["area + 4*timing"],
        Profile::Timing3 => &["timing", "area"],
    }
}

fn explain(opt: &Value, failed: bool) -> Result<Value, String> {
    if opt["revision"] != REVISION {
        return Err(format!("expected optimization revision {REVISION}"));
    }
    let profile = Profile::deserialize(&opt["profile"]).map_err(|e| e.to_string())?;
    let timing = opt["timing_applicable"]
        .as_bool()
        .ok_or("missing timing_applicable")?;
    if !failed && (opt["opt"] != opt["profile"] || !opt["source"].is_string()) {
        return Err("inconsistent profile or missing source".into());
    }
    let candidates = opt["candidates"]
        .as_array()
        .filter(|rows| !rows.is_empty())
        .ok_or("missing candidates")?;
    let mut rows = BTreeMap::new();
    let mut rejected = 0;
    let mut dominated = 0;
    let mut reasons = BTreeMap::new();
    for row in candidates {
        let key = row["key"].as_str().ok_or("missing physical key")?;
        if rows.insert(key, row).is_some() {
            return Err(format!("duplicate physical key {key}"));
        }
        let errors = row["rejected"].as_array().ok_or("missing rejection list")?;
        if errors.is_empty() {
            let scores = row["score"].as_array().ok_or("missing candidate score")?;
            if scores.len() != criteria(profile, timing).len()
                || !scores.iter().all(Value::is_string)
            {
                return Err("score does not match the profile".into());
            }
        } else if !row["score"].is_null() {
            return Err("rejected candidate has a score".into());
        }
        if !errors.is_empty() {
            rejected += 1;
            for error in errors {
                let reason = error.as_str().ok_or("expected rejection text")?;
                let entry = reasons.entry(reason).or_insert((0usize, row));
                entry.0 += 1;
            }
        } else if row["dominated_by"].is_string() {
            dominated += 1;
        }
    }
    let frontier = rows.len() - rejected - dominated;
    if failed != (rejected == rows.len()) {
        return Err("rejection count inconsistent with delivery".into());
    }
    let selected = |field: &str, required: bool| -> Result<Value, String> {
        let id = opt.get(field).ok_or_else(|| format!("missing {field}"))?;
        if !required && id.is_null() {
            return Ok(Value::Null);
        }
        let row = id
            .as_str()
            .and_then(|key| rows.get(key))
            .ok_or_else(|| format!("{field} not found in candidates"))?;
        let eligible = if field == "witness" {
            failed && row["score"].is_null()
        } else {
            required && row["score"].is_array()
        };
        if !eligible || !row["dominated_by"].is_null() {
            return Err(format!("inconsistent {field} eligibility"));
        }
        choice(row)
    };
    let winner = selected("winner", !failed)?;
    let runner_up = selected("runner_up", frontier > 1)?;
    let witness = selected("witness", false)?;
    if !failed
        && (!opt["decided_by"].is_string()
            || opt["winner"] == opt["runner_up"]
            || (frontier > 1) != opt["winner_minus_runner_up"].is_object())
    {
        return Err("invalid selection decision".into());
    }
    let mut failures = vec![];
    for (reason, (count, row)) in reasons {
        let example = choice(row)?;
        failures.push(json!({
            "reason":reason,"count":count,"mapping":example["mapping"],
            "sites":example["sites"],"routes":example["routes"]
        }));
    }
    Ok(json!({
        "profile":profile,"source":opt["source"],"revision":REVISION,
        "criteria":criteria(profile,timing),"timing_applicable":timing,
        "peak_basis":opt["peak_basis"],
        "decided_by":opt["decided_by"],"available":opt["available"],
        "counts":{"candidates":rows.len(),"rejected":rejected,"dominated":dominated,"frontier":frontier},
        "winner":winner, "runner_up":runner_up, "witness":witness,
        "winner_minus_runner_up":opt["winner_minus_runner_up"],
        "rejections":failures,"mapping_failures":opt["mapping_failures"],
        "search_conflicts":opt["search_conflicts"], "layouts_exhaustive":opt["layouts_exhaustive"],
        "search_trials":opt["search_trials"], "sampled_trials":opt["sampled_trials"],
    }))
}

pub(super) fn read(path: &Path) -> Result<Value, String> {
    let text = fs::read_to_string(path).map_err(|e| e.to_string())?;
    if let Some(raw) = text
        .lines()
        .last()
        .and_then(|line| line.strip_prefix(REJECTION))
    {
        let selection = explain(&decode_report(raw)?, true)?;
        return Ok(json!({"status":"no_eligible_candidate","selection":selection}));
    }
    let report = decode_report(&text)?;
    implemented(&report).map(|(summary, _)| summary)
}

pub(in crate::commands::device) fn implemented(
    report: &Value,
) -> Result<(Value, Vec<String>), String> {
    if report["schema"] != 1 || report["status"] != "ok" || report["implementation"] != "native" {
        return Err("expected a native schema 1 implementation report".into());
    }
    for field in [
        "part",
        "package",
        "revision",
        "top",
        "timing",
        "image_sha256",
    ] {
        if !report[field].is_string() {
            return Err(format!("missing {field}"));
        }
    }
    let analysis = &report["timing_analysis"];
    if !analysis["coverage"].is_object() || !report["resources"].is_object() {
        return Err("missing timing coverage or resources".into());
    }
    let scenarios = &analysis["scenarios"];
    let selection = report
        .get("optimization")
        .map(|opt| explain(opt, false))
        .transpose()?;
    let mut summary = json!({
        "status":"implemented","top":report["top"],"config":report["config"],"seed":report["seed"],
        "part":report["part"],"package":report["package"],"revision":report["revision"],
        "image_sha256":report["image_sha256"],"pins":report["pins"],
        "mapping":report["mapping"],"resources":report["resources"],"switches":report["switches"],
        "timing":report["timing"],"coverage":analysis["coverage"],
        "scenarios":scenarios["status"],"worst_known":scenarios["worst_known"],
        "selection":selection
    });
    let disabled = report
        .get("disabled_switches")
        .map(disabled_switches)
        .transpose()
        .map_err(|e| e.to_string())?
        .unwrap_or_default();
    if !disabled.is_empty() {
        summary["disabled_switches"] = json!(disabled);
    }
    Ok((summary, disabled))
}
