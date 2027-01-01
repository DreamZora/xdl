//! Keep paired samples: subtracting minima across unrelated placements
//! hides regressions. Only the same-edge setup path has usable slack here.
use super::{source, Clock, Inputs};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

fn positive(value: &Value) -> Result<f64, String> {
    value
        .as_f64()
        .filter(|v| v.is_finite() && *v > 0.0)
        .ok_or_else(|| format!("E_PHYSICAL_TIMING: expected a positive number, got {value}"))
}

pub(super) fn route(
    inputs: &Inputs,
    clock: &Clock,
    counts: &BTreeMap<String, i64>,
    log: &str,
    routed: &Value,
    raw: &Value,
) -> Result<Value, String> {
    let top = &routed["modules"]["top"];
    let settings = &top["settings"];
    let part = &inputs.target.part;
    if settings["arch.type"] != *part
        || settings["arch.package"] != inputs.package.packages[part]
        || settings["placer"] != "heap"
        || settings["router"] != "router1"
        || ["route", "place", "threads"].iter().any(|k| {
            settings[k]
                .as_str()
                .and_then(|s| u32::from_str_radix(s, 2).ok())
                != Some(1)
        })
    {
        return Err(
            "E_PHYSICAL_IDENTITY: missing routing or wrong part, footprint or settings".into(),
        );
    }
    let tag = settings["seed"].as_str().ok_or("missing seed identity")?;
    let mut sites = BTreeSet::new();
    for name in inputs.pins.keys() {
        let cell = format!("{name}{}", inputs.package.io_suffix);
        let bel = top["cells"][cell]["attributes"]["NEXTPNR_BEL"]
            .as_str()
            .ok_or_else(|| format!("E_PHYSICAL_PIN: missing placement of {name}"))?;
        if !sites.insert(bel) || !log.contains(&format!("constrained '{name}' to bel '{bel}'")) {
            return Err(format!(
                "E_PHYSICAL_PIN: placement mismatch for {name} at {bel}"
            ));
        }
    }
    let usage = raw["utilization"]
        .as_object()
        .ok_or("missing utilization")?;
    for (kind, amount) in usage {
        let count = amount["used"].as_i64().ok_or("missing cell count")?;
        if count != *counts.get(kind).unwrap_or(&0)
            || count
                > amount["available"]
                    .as_i64()
                    .ok_or("missing device capacity")?
        {
            return Err(format!(
                "E_PHYSICAL_IDENTITY: inconsistent utilization for {kind}"
            ));
        }
    }
    if !counts.keys().all(|kind| usage.contains_key(kind))
        || !usage.contains_key(&inputs.package.logic)
    {
        return Err("E_PHYSICAL_IDENTITY: placement inventory does not match routed cells".into());
    }
    let clock_name = format!("{}{}", clock.name, inputs.package.clock_suffix);
    let fmax = raw["fmax"].as_object().ok_or("missing clock report")?;
    if fmax.len() != 1 || !fmax.contains_key(&clock_name) {
        return Err(format!(
            "E_PHYSICAL_TIMING: expected one routed clock {clock_name}"
        ));
    }
    let freq = &fmax[&clock_name];
    let period = 1_000_000.0 / positive(&freq["constraint"])?;
    if (period - clock.period_ps as f64).abs() > 0.5 {
        return Err("E_PHYSICAL_TIMING: actual target differs from requested period".into());
    }
    Ok(
        json!({"utilization":usage,"logic":usage[&inputs.package.logic]["used"],
      "tool_seed":tag,"clock":clock_name,"estimate_mhz":freq["achieved"]}),
    )
}

pub(super) fn paths(
    inputs: &Inputs,
    clock: &Clock,
    map: &Value,
    mapped: &Value,
    routed: &Value,
    raw: &Value,
) -> Result<Value, String> {
    let mut paths = json!({});
    let clk = format!("{}{}", clock.name, inputs.package.clock_suffix);
    let edge = format!("posedge {clk}");
    for p in raw["critical_paths"]
        .as_array()
        .ok_or("missing critical paths")?
    {
        let kind = match (p["from"].as_str(), p["to"].as_str()) {
            (Some(f), Some(t)) if f == edge && t == edge => "setup",
            (Some("<async>"), Some(t)) if t == edge => "input",
            (Some(f), Some("<async>")) if f == edge => "output",
            (Some("<async>"), Some("<async>")) => "combinational",
            _ => return Err("E_PHYSICAL_TIMING: unsupported clock relationship".into()),
        };
        if paths.get(kind).is_some() {
            return Err(format!("duplicate critical path for {kind}"));
        }
        let mut trace = source::trace(&inputs.origin, map, mapped, routed, p)?;
        let arcs = p["path"].as_array().ok_or("missing critical path")?;
        if kind == "setup"
            && (arcs[0]["type"] != "clk-to-q" || arcs.last().unwrap()["type"] != "setup")
        {
            return Err("E_PHYSICAL_TIMING: missing clock launch or setup arc".into());
        }
        let mut total = 0.0;
        for arc in arcs {
            let delay = arc["delay"]
                .as_f64()
                .filter(|n| n.is_finite())
                .ok_or("invalid arc delay")?;
            total += delay;
        }
        let delay_ps = (total * 1000.0).round() as i64;
        trace["delay_ps"] = json!(delay_ps);
        trace["slack_ps"] = Value::Null;
        if kind == "setup" {
            let period = 1_000_000.0 / positive(&raw["fmax"][&clk]["achieved"])?;
            if (period - total * 1000.0).abs() > 1.0 || delay_ps <= 0 {
                return Err(
                    "E_PHYSICAL_TIMING: critical path and same-clock estimate disagree".into(),
                );
            }
            trace["slack_ps"] = json!(clock.period_ps - delay_ps);
        }
        paths[kind] = trace;
    }
    if paths.get("setup").is_none() {
        return Err("E_PHYSICAL_TIMING: no same-edge setup path".into());
    }
    Ok(paths)
}

fn threshold(
    limits: &BTreeMap<String, i64>,
    key: &str,
    value: i64,
    seed: Option<u32>,
    issues: &mut Vec<Value>,
) {
    if let Some(limit) = limits.get(key) {
        if value > *limit {
            issues.push(json!({"quantity":key,"increase":value,"limit":limit,"seed":seed}));
        }
    }
}

pub(super) fn compare(
    inputs: &Inputs,
    clock: &Clock,
    runs: &[Value; 2],
    versions: Value,
) -> Result<Value, String> {
    let mut issues = vec![];
    let mut mapped = json!({});
    let limits = &inputs.target.max_increase;
    for key in ["lut", "ff", "ram", "dsp", "other"] {
        let increase =
            runs[1]["mapped"][key].as_i64().unwrap() - runs[0]["mapped"][key].as_i64().unwrap();
        mapped[key] = json!(increase);
        threshold(limits, key, increase, None, &mut issues);
    }
    let mut seeds = BTreeSet::new();
    let mut pairs = Vec::new();
    for (i, &seed) in inputs.target.seeds.iter().enumerate() {
        let a = &runs[0]["routes"][i];
        let b = &runs[1]["routes"][i];
        if a["tool_seed"] != b["tool_seed"] || !seeds.insert(a["tool_seed"].as_str().unwrap()) {
            return Err(format!(
                "E_PHYSICAL_IDENTITY: seed group mismatch at {seed}"
            ));
        }
        let logic = b["logic"].as_i64().unwrap() - a["logic"].as_i64().unwrap();
        threshold(limits, "logic", logic, Some(seed), &mut issues);
        let left = &a["paths"]["setup"];
        let right = &b["paths"]["setup"];
        let delay = right["delay_ps"].as_i64().unwrap() - left["delay_ps"].as_i64().unwrap();
        threshold(limits, "delay_ps", delay, Some(seed), &mut issues);
        for (name, side) in [("old", left), ("new", right)] {
            if side["slack_ps"].as_i64().unwrap() < 0 {
                issues.push(
                    json!({"quantity":"slack_ps","value":side["slack_ps"],"side":name,"seed":seed}),
                );
            }
        }
        let io_delta = |key: &str| -> Option<i64> {
            Some(b["paths"][key]["delay_ps"].as_i64()? - a["paths"][key]["delay_ps"].as_i64()?)
        };
        pairs.push(
            json!({"seed":seed,"logic":logic,"delay_ps":delay,"slack_ps":-delay,
            "input_delay_ps":io_delta("input"),"output_delay_ps":io_delta("output") }),
        );
    }
    Ok(
        json!({"format":"xumi-physical-diff-v1","target":inputs.identity(),"versions":versions,
        "clock":clock.name,"period_ps":clock.period_ps,
        "old":runs[0],"new":runs[1],"delta":{"mapped":mapped,"routes":pairs},
        "budget":{"passed":issues.is_empty(),"violations":issues},
        "timing":{"status":"incomplete","setup":"nextpnr_same_clock_estimate","hold":"not_checked",
        "io":"internal_delay_only","unverified":["minimum_delay","clock_skew","pad_delay","control_arcs"],
        "signoff":false}}),
    )
}

fn endpoint(pin: &Value) -> String {
    let location = pin["sources"].as_array().and_then(|l| l.first());
    if let Some(loc) = location {
        format!(
            "{} at {}:{} ({})",
            loc["path"].as_str().unwrap(),
            loc["source"].as_str().unwrap(),
            loc["line"],
            pin["status"].as_str().unwrap()
        )
    } else {
        format!("{} (unresolved)", pin["cell"].as_str().unwrap())
    }
}

pub(super) fn render(p: &Value) -> String {
    let target = &p["target"];
    let mut out = format!(
        "Physical comparison: {}/{}; {} ps period\n",
        target["part"].as_str().unwrap(),
        target["footprint"].as_str().unwrap(),
        p["period_ps"]
    );
    for key in ["lut", "ff", "ram", "dsp"] {
        writeln!(
            out,
            "  {}: {} -> {} ({:+})",
            key.to_uppercase(),
            p["old"]["mapped"][key],
            p["new"]["mapped"][key],
            p["delta"]["mapped"][key].as_i64().unwrap()
        )
        .unwrap();
    }
    for (i, pair) in p["delta"]["routes"].as_array().unwrap().iter().enumerate() {
        writeln!(
            out,
            "  Seed {}: setup delay {:+} ps; slack {:+} ps",
            pair["seed"],
            pair["delay_ps"].as_i64().unwrap(),
            pair["slack_ps"].as_i64().unwrap()
        )
        .unwrap();
        for key in ["old", "new"] {
            let route = &p[key]["routes"][i];
            let path = &route["paths"]["setup"];
            writeln!(
                out,
                "    {key}: {} packed logic cells; {} ps, slack {} ps; {} -> {}",
                route["logic"],
                path["delay_ps"],
                path["slack_ps"],
                endpoint(&path["start"]),
                endpoint(&path["end"])
            )
            .unwrap();
        }
    }
    out.push_str(
        "  Timing estimate only: hold, pad delays, clock skew and control arcs unverified.\n",
    );
    if p["budget"]["passed"] == true {
        out.push_str("  Comparison budget met.\n");
    } else {
        writeln!(out, "  Budget exceeded: {}", p["budget"]["violations"]).unwrap();
    }
    out
}
