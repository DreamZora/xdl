//! Compare against an independent reference, keeping the optional monitor
//! separate: its trigger never restricts the equivalence proof.
use super::formal::{self, Interface, Work};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fmt::Write;
use std::time::Duration;
use xumi::project::Build;
use xumi::sim::Values;

const GOALS: [(&str, &str); 3] = [
    ("equivalence", "xumi_mismatch"),
    ("assertion", "xumi_failed"),
    ("activation", "xumi_hit"),
];

pub(in crate::commands) enum Reference<'a> {
    Design(&'a Build),
    Spec(&'a str),
}

impl Reference<'_> {
    fn design(&self) -> Option<&Build> {
        match self {
            Self::Design(build) => Some(build),
            Self::Spec(_) => None,
        }
    }
    fn monitor(&self) -> bool {
        matches!(self, Self::Spec(_))
    }
}

fn wrapper(top: &Interface, monitor: bool) -> String {
    let mut ports: Vec<_> = top
        .inputs
        .iter()
        .map(|(pin, width)| format!("input [{}:0] \\{pin} ", width - 1))
        .collect();
    ports.push("output xumi_mismatch".into());
    if monitor {
        ports.push("output xumi_hit, output xumi_ok, output xumi_failed".into());
    }
    let mut instances = String::new();
    let mut differences = Vec::new();
    for (module, role) in [
        ("XumiActual", "actual"),
        ("Reference", "expected"),
        ("Monitor", "monitor"),
    ] {
        if role == "monitor" && !monitor {
            break;
        }
        let mut pins: Vec<_> = top
            .inputs
            .keys()
            .map(|pin| format!(".\\{pin} (\\{pin} )"))
            .collect();
        for (pin, width) in &top.outputs {
            let tag = if role == "monitor" { "actual" } else { role };
            if role != "monitor" {
                ports.push(format!("output [{}:0] xumi_{tag}_{pin}", width - 1));
            }
            if role == "actual" {
                differences.push(format!("(xumi_actual_{pin} != xumi_expected_{pin})"));
            }
            pins.push(format!(".\\{pin} (xumi_{tag}_{pin})"));
        }
        if role == "monitor" {
            pins.push(".xumi_trigger(xumi_hit)".into());
            pins.push(".xumi_ok(xumi_ok)".into());
        }
        writeln!(instances, "{module} xumi_{role}({});", pins.join(", ")).unwrap();
    }
    let mut text = format!("module XumiCheck({});\n{instances}", ports.join(", "));
    writeln!(text, "assign xumi_mismatch = {};", differences.join(" || ")).unwrap();
    if monitor {
        text.push_str("assign xumi_failed = xumi_hit && !xumi_ok;\n");
    }
    text.push_str("endmodule\n");
    text
}

// Each Xumi build may contain the same module names with different behavior.
// Flatten them independently before copying the two tops into the checker.
fn load(work: &Work, build: &Build, target: &str, file: &str) -> Result<String, String> {
    let loader = formal::read(target)?;
    let rtl = build
        .rtl(target, false, false)
        .map_err(|e| format!("{}: {}: {}", build.top, e.code, e.message))?;
    work.write(file, &rtl)?;
    Ok(format!("{loader} {file}\nhierarchy -check -top {}\nproc\ncheck -assert\nflatten\nopt_clean\ndesign -stash {file}\n",build.top))
}

fn validate_ports(top: &Interface, monitor: bool, design: &Value) -> Result<(), String> {
    for module in ["XumiActual", "Reference", "Monitor"] {
        if module == "Monitor" && !monitor {
            break;
        }
        let mut expected: BTreeMap<_, _> = top
            .inputs
            .iter()
            .map(|(name, &width)| (name.as_str(), ("input", width)))
            .collect();
        let direction = if module == "Monitor" {
            "input"
        } else {
            "output"
        };
        expected.extend(
            top.outputs
                .iter()
                .map(|(name, &width)| (name.as_str(), (direction, width))),
        );
        if module == "Monitor" {
            expected.insert("xumi_trigger", ("output", 1));
            expected.insert("xumi_ok", ("output", 1));
        }
        let ports = design["modules"][module]["ports"]
            .as_object()
            .ok_or_else(|| format!("E_VERIFY: missing {module}"))?;
        let actual: BTreeMap<_, _> = ports
            .iter()
            .map(|(name, pin)| {
                (
                    name.as_str(),
                    (
                        pin["direction"].as_str().unwrap_or_default(),
                        pin["bits"].as_array().map_or(0, Vec::len),
                    ),
                )
            })
            .collect();
        if actual != expected {
            return Err(format!(
                "E_VERIFY: {module} interface mismatch: expected {expected:?}, got {actual:?}"
            ));
        }
    }
    Ok(())
}

fn netlist(work: &Work, file: &str) -> Result<Value, String> {
    serde_json::from_str(&work.read(file)?).map_err(|e| format!("E_VERIFY: {file}: {e}"))
}

fn simulator(build: &Build) -> Result<xumi::sim::Interpreter<'_>, String> {
    build
        .simulation_plan()
        .and_then(|plan| plan.interpreter())
        .map_err(|e| format!("{}: {}: {}", build.top, e.code, e.message))
}

fn sample(
    sim: &mut xumi::sim::Interpreter<'_>,
    inputs: &Values,
    sequential: bool,
) -> Result<Option<Values>, String> {
    let row = sim
        .step(inputs)
        .map_err(|e| format!("{}: {}", e.code, e.message))?;
    Ok(if sequential {
        row.before
    } else {
        Some(row.after)
    })
}

fn pins(top: &Interface, frame: &Values, side: &str) -> Values {
    top.outputs
        .keys()
        .map(|name| (name.clone(), frame[&format!("xumi_{side}_{name}")].clone()))
        .collect()
}

fn replay(
    build: &Build,
    reference: &Reference<'_>,
    top: &Interface,
    log: &str,
    inputs: &[Values],
) -> Result<Value, String> {
    let mut widths = BTreeMap::new();
    for (pin, width) in &top.outputs {
        for side in ["actual", "expected"] {
            widths.insert(format!("xumi_{side}_{pin}"), *width);
        }
    }
    widths.insert("xumi_mismatch".into(), 1);
    if reference.monitor() {
        for name in ["xumi_hit", "xumi_ok", "xumi_failed"] {
            widths.insert(name.into(), 1);
        }
    }
    let sequential = top.clock.is_some();
    let frames = formal::rows(log, &widths, inputs.len(), sequential)?;
    let mut sim = simulator(build)?;
    let mut old = reference.design().map(simulator).transpose()?;
    let mut samples = Vec::new();
    for (index, (input, frame)) in inputs.iter().zip(frames).enumerate() {
        let step = index + 1;
        let actual = sample(&mut sim, input, sequential)?;
        let previous = old
            .as_mut()
            .map(|sim| sample(sim, input, sequential))
            .transpose()?;
        let Some(actual) = actual else { continue };
        let expected = pins(top, &frame, "expected");
        if actual != pins(top, &frame, "actual")
            || previous
                .as_ref()
                .is_some_and(|v| v.as_ref() != Some(&expected))
        {
            return Err(format!(
                "E_VERIFY: solver and interpreter disagree at step {step}"
            ));
        }
        if (actual != expected) != frame["xumi_mismatch"].bit(0) {
            return Err(format!(
                "E_VERIFY: inconsistent equivalence witness at step {step}"
            ));
        }
        let mut row = json!({"step":step,"expected":formal::values(&expected),"actual":formal::values(&actual)});
        if reference.monitor() {
            let hit = frame["xumi_hit"].bit(0);
            let ok = frame["xumi_ok"].bit(0);
            if (hit && !ok) != frame["xumi_failed"].bit(0) {
                return Err(format!(
                    "E_VERIFY: inconsistent monitor witness at step {step}"
                ));
            }
            row["trigger"] = json!(hit);
            row["ok"] = json!(ok);
        }
        samples.push(row);
    }
    Ok(
        json!({"engine":"interpreter","phase":if sequential {"before"} else {"after"},"samples":samples}),
    )
}

pub(in crate::commands) fn check(
    build: &Build,
    reference: Reference<'_>,
    target: &str,
    depth: usize,
    yosys: &str,
    timeout: Duration,
) -> Result<Value, String> {
    let top = Interface::new(build)?;
    if !(2..=4096).contains(&depth) {
        return Err("E_VERIFY: depth must be in 2..=4096".into());
    }
    let work = Work::new()?;
    let mut script = load(&work, build, target, "actual")?;
    match reference {
        Reference::Design(old) => {
            let baseline = Interface::new(old)?;
            if top.inputs != baseline.inputs
                || top.outputs != baseline.outputs
                || top.clock != baseline.clock
                || top.reset != baseline.reset
            {
                return Err(format!(
                    "E_VERIFY: interface mismatch: old {baseline:?}, new {top:?}"
                ));
            }
            script.push_str(&load(&work, old, target, "expected")?);
            writeln!(
                script,
                "design -copy-from expected -as Reference {}",
                old.top
            )
            .unwrap();
        }
        Reference::Spec(path) => {
            work.write("spec.v", &crate::read_source(path)?)?;
            script.push_str("read_verilog -sv spec.v\n");
        }
    }
    writeln!(
        script,
        "design -copy-from actual -as XumiActual {}",
        build.top
    )
    .unwrap();
    work.write("check.sv", &wrapper(&top, reference.monitor()))?;
    script.push_str("read_verilog -sv check.sv\nhierarchy -check -top XumiCheck\nproc\ncheck -assert\nwrite_json ports.json\nflatten\nopt_clean\nwrite_json flat.json\n");
    let sequential = top.clock.is_some();
    let (first, last) = if sequential { (2, depth) } else { (1, 1) };
    let goals = &GOALS[..if reference.monitor() { 3 } else { 1 }];
    for step in first..=last {
        let bounds = top
            .reset
            .as_ref()
            .map(|reset| format!("-seq {step} -set-at 1 {reset} 1 -prove-skip 1"))
            .unwrap_or_default();
        for (check, marker) in goals {
            writeln!(
                script,
                "tee -o {check}.{step} sat {bounds} -prove {marker} 0 -show-ports -timeout {}",
                timeout.as_secs().clamp(1, i32::MAX as u64)
            )
            .unwrap();
        }
    }
    work.run(yosys, &script, timeout)?;
    validate_ports(&top, reference.monitor(), &netlist(&work, "ports.json")?)?;
    let flat = netlist(&work, "flat.json")?;
    formal::validate_flat(&top, &flat)?;
    let pass = if sequential { "bounded" } else { "proved" };
    let mut checks = json!({});
    let mut failed = false;
    for &(check, marker) in goals {
        let activation = check == "activation";
        let mut found = None;
        for step in first..=last {
            let log = work.read(&format!("{check}.{step}"))?;
            let witness = formal::model(&log, &top, step, marker)?;
            if let Some(earliest) = found {
                if witness.as_ref().is_none_or(|v| v.len() < earliest) {
                    return Err(format!(
                        "E_VERIFY: inconsistent {check} verdict at step {step}"
                    ));
                }
            } else if let Some(inputs) = witness {
                if inputs.len() != step {
                    return Err(format!(
                        "E_VERIFY: missed earlier {check} witness at step {step}"
                    ));
                }
                found = Some(step);
                failed |= !activation;
                let replay = replay(build, &reference, &top, &log, &inputs)?;
                checks[check] = json!({"status":if activation{"reached"}else{"counterexample"},"step":step,
                    "inputs":inputs.iter().map(formal::values).collect::<Vec<_>>(),"replay":replay});
            }
        }
        if found.is_none() {
            let status = match (activation, sequential) {
                (true, true) => "not_reached",
                (true, false) => "unreachable",
                _ => pass,
            };
            checks[check] = json!({"status":status});
        }
    }
    let uncovered = reference.monitor() && checks["activation"]["status"] != "reached";
    if uncovered {
        if checks["assertion"]["status"] == "counterexample" {
            return Err("E_VERIFY: assertion failed without a reachable trigger".into());
        }
        checks["assertion"]["status"] = json!("uncovered");
    }
    let status = if failed {
        "counterexample"
    } else if uncovered {
        "uncovered"
    } else {
        pass
    };
    Ok(
        json!({"format":"xumi-verify-v1","module":top.name,"reference":reference.design().map(|b|b.top.as_str()).unwrap_or("Reference"),
        "target":target,"status":status,"first":first,"last":last,"reset":top.reset,"checks":checks,"solver":flat["creator"]}),
    )
}
