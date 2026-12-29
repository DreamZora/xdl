//! The reachable search and the stronger arbitrary-state window are separate
//! obligations. Only a reachable, independently replayed trace refutes the DUT.
use super::*;
use crate::commands::verify::formal::{model, proved, read, validate_flat};

// Escape user names even when they are Verilog keywords.
fn id(name: &str) -> String {
    format!("\\{name} ")
}

fn monitor(top: &Interface, check: &Check, domain: &Domain) -> Result<(String, usize)> {
    let mut ports = top
        .inputs
        .iter()
        .map(|(name, width)| format!("input [{}:0] {}", width - 1, id(name)))
        .collect::<Vec<_>>();
    for pin in ["xdl_hit", "xdl_checked", "xdl_failed"] {
        ports.push(format!("output {pin}"));
    }
    let mut text = format!("module XdlCheck({});\n", ports.join(", "));
    for (name, width) in &top.outputs {
        writeln!(text, "wire [{}:0] {};", width - 1, id(name)).unwrap();
    }
    let wires = top
        .inputs
        .keys()
        .chain(top.outputs.keys())
        .map(|pin| format!(".{0}({0})", id(pin)))
        .collect::<Vec<_>>()
        .join(", ");
    writeln!(text, "{}xdl_dut({wires});", id(&top.name)).unwrap();
    let clock = id(&domain.clock);
    let mut live = format!("!{}", id(domain.reset.as_ref().unwrap()));
    if let Some(pin) = &check.cancel {
        live.push_str(&format!(" && !{}", id(pin)));
    }
    if let Rule::Response {
        enable: Some(pin), ..
    } = &check.rule
    {
        live.push_str(&format!(" && {}", id(pin)));
    }
    let mut trigger = check
        .trigger
        .iter()
        .map(|pin| id(pin))
        .collect::<Vec<_>>()
        .join(" && ");
    if let Rule::Stable { valid, ready, .. } = &check.rule {
        trigger = format!("{} && !{}", id(valid), id(ready));
    } else if trigger.is_empty() {
        trigger = "1'b1".into();
    }
    writeln!(
        text,
        "wire xdl_live = {live};\nassign xdl_hit = xdl_live && {trigger};"
    )
    .unwrap();
    let width = |key: &str| top.inputs.get(key).unwrap_or_else(|| &top.outputs[key]);
    let history = match &check.rule {
        Rule::Assert { pin, equals } => {
            writeln!(
                text,
                "assign xdl_checked = xdl_hit;
assign xdl_failed = xdl_hit && ({} != {}'d{equals});",
                id(pin),
                width(pin)
            )
            .unwrap();
            0
        }
        Rule::Response { pin, within, .. } => {
            let last = within - 1;
            let response = id(pin);
            writeln!(
                text,
                "reg [{last}:0] xdl_age;
assign xdl_checked = xdl_live && (|xdl_age) && ({response} || xdl_age[{last}]);
assign xdl_failed = xdl_live && xdl_age[{last}] && !{response};
always @(posedge {clock})
    if (!xdl_live) xdl_age <= 0;
    else xdl_age <= ({response} ? 0 : (xdl_age << 1)) | xdl_hit;"
            )
            .unwrap();
            *within
        }
        Rule::Past { .. } | Rule::Stable { .. } => {
            let (source, target, bits, cycles) = match &check.rule {
                Rule::Past {
                    source,
                    target,
                    cycles,
                } => (id(source), id(target), *width(source), *cycles),
                Rule::Stable { valid, fields, .. } => {
                    let pins = std::iter::once(valid).chain(fields);
                    let names = pins
                        .clone()
                        .map(|pin| id(pin))
                        .collect::<Vec<_>>()
                        .join(", ");
                    (names.clone(), names, pins.map(|k| width(k)).sum(), 1)
                }
                _ => unreachable!(),
            };
            let last = cycles - 1;
            let size = bits
                .checked_mul(cycles)
                .filter(|&n| n <= i32::MAX as usize)
                .ok_or("monitor width exceeds Verilog integer range")?;
            let hi = size - 1;
            let lo = size - bits;
            writeln!(
                text,
                "reg [{last}:0] xdl_due;
reg [{hi}:0] xdl_history;
assign xdl_checked = xdl_live && xdl_due[{last}];
assign xdl_failed = xdl_checked && (xdl_history[{hi}:{lo}] != {{{target}}});
always @(posedge {clock}) begin
    if (!xdl_live) xdl_due <= 0;
    else xdl_due <= (xdl_due << 1) | xdl_hit;
    xdl_history <= (xdl_history << {bits}) | {{{source}}};
end"
            )
            .unwrap();
            cycles
        }
        _ => return Err("unsupported formal property".into()),
    };
    if history >= i32::MAX as usize {
        return Err("monitor history exceeds the Yosys step range".into());
    }
    text.push_str("endmodule\n");
    Ok((text, history))
}

pub(super) fn solve(files: &Files, build: &Build, check: &Check, domain: &Domain) -> Result<Value> {
    let top = Interface::new(build)?;
    let (monitor, history) = monitor(&top, check, domain)?;
    let Mode::Formal {
        target,
        yosys,
        depth,
    } = &check.mode
    else {
        return Ok(Value::String(monitor));
    };
    if *depth > i32::MAX as usize {
        return Err("--depth exceeds the Yosys step range".into());
    }
    let reset = domain.reset.as_ref().unwrap();
    let mut script = format!(
        "{} dut
read_verilog monitor.v
hierarchy -check -top XdlCheck
proc
check -assert
flatten
opt_clean
write_json flat.json
",
        read(target)?
    );
    for pin in ["hit", "checked", "failed"] {
        writeln!(script,"tee -o {pin} sat -seq {depth} -set-at 1 {reset} 1 -prove-skip 1 -prove xdl_{pin} 0 -show-ports -timeout 10").unwrap();
    }
    writeln!(
        script,
        "tee -o window sat -seq {} -prove-skip {history} -prove xdl_failed 0 -timeout 10",
        history + 1
    )
    .unwrap();
    let work = Work::new()?;
    work.write("monitor.v", &monitor)?;
    work.write(
        "dut",
        &build
            .rtl(target, false, false)
            .map_err(|e| files.diagnostic(e))?,
    )?;
    work.run(yosys, &script, Duration::from_secs(60))?;
    let flat = serde_json::from_str(&work.read("flat.json")?)
        .map_err(|e| format!("invalid flattened Yosys output: {e}"))?;
    validate_flat(&top, &flat)?;
    let witness = |key: &str| model(&work.read(key)?, &top, *depth, &format!("xdl_{key}"));
    let hit = witness("hit")?.is_some();
    let checked = witness("checked")?.is_some();
    let universal = proved(&work.read("window")?)?;
    let mut report = json!({"module":top.name,"target":target,"depth":depth,"phase":"before",
        "trigger_reached":hit,"obligation_checked":checked});
    let status = if let Some(inputs) = witness("failed")? {
        if !hit || !checked || universal {
            return Err("counterexample contradicts coverage or proof".into());
        }
        let replay = replay::check(files, build, check, domain, domain, &inputs)?;
        if replay["status"] != "counterexample" || replay["first"]["sample"] != inputs.len() {
            return Err("solver and interpreter disagree about first failure".into());
        }
        report["inputs"] = Value::Array(inputs.iter().map(values).collect());
        report["replay"] = replay;
        "counterexample"
    } else if !hit {
        "not_triggered"
    } else if !checked {
        "unobserved"
    } else if universal {
        "proved"
    } else {
        "bounded"
    };
    report["status"] = json!(status);
    Ok(report)
}
