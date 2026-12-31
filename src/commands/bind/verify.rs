//! Bounded, explicit checks on the delivered physical leaves. The logical
//! render is the combinational reference; clocked data also have a queue oracle.
use crate::commands::process::checked;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

const LIMIT: Duration = Duration::from_secs(30);
const MAX_BITS: u64 = 16;

pub(super) struct Icarus {
    pub(super) compiler: PathBuf,
    pub(super) runtime: PathBuf,
}

impl Icarus {
    fn compile(&self, cwd: &Path, args: &[&str], models: &BTreeSet<String>) -> Result<(), String> {
        let result = checked(
            Command::new(&self.compiler)
                .current_dir(cwd)
                .arg("-Wall")
                .args(args)
                .args(models),
            LIMIT,
        )
        .map_err(|e| format!("E_SIM: {e}"))?;
        for line in String::from_utf8_lossy(&result.stderr).lines() {
            let msg = line.to_ascii_lowercase();
            if (msg.contains("expects ") && msg.contains("bit"))
                || msg.contains("dangling input port")
                || (msg.contains("parameter ") && msg.contains("not found"))
                || msg.contains("coerced to")
            {
                return Err(format!("E_PIN: {line}"));
            }
        }
        Ok(())
    }

    pub(super) fn verify(
        &self,
        cwd: &Path,
        report: &mut Value,
        mapping: &Value,
        rtl: &BTreeMap<String, String>,
    ) -> Result<(), String> {
        let top = report["top"].as_str().unwrap();
        let root = &mapping["definitions"][top];
        let leaves = report["definitions"].as_object().unwrap();
        let models = leaves
            .values()
            .map(|entry| format!("products/{}", entry["model"]["file"].as_str().unwrap()))
            .collect();
        let mut sites = BTreeMap::<_, Vec<_>>::new();
        for (path, item) in report["instances"].as_object().unwrap() {
            sites
                .entry(item["definition"].as_str().unwrap())
                .or_default()
                .push(path);
        }
        let mut cases = BTreeMap::new();
        for (lang, mode) in [("v", "-g2005"), ("sv", "-g2012")] {
            let top = root[lang]["name"]
                .as_str()
                .unwrap()
                .trim()
                .trim_start_matches('\\');
            let logical = format!("model.{lang}");
            let bound = format!("products/bound.{lang}");
            let design = format!("products/{logical}");
            // Standalone dialect checks happen without a testbench. Ignore
            // missing cells only in the syntax pass before loading the models.
            self.compile(cwd, &[mode, "-tnull", "-s", top, &design], &BTreeSet::new())?;
            self.compile(
                cwd,
                &[mode, "-tnull", "-i", "-s", top, &bound],
                &BTreeSet::new(),
            )?;
            self.compile(cwd, &["-g2012", "-tnull", "-s", top, &bound], &models)?;

            let lines: Vec<_> = rtl[&logical].lines().collect();
            for (id, leaf) in leaves {
                let location = &mapping["definitions"][id][lang];
                let context = |e: String| {
                    format!(
                        "{lang}: {} {} {:?}: {e}",
                        leaf["binding"].as_str().unwrap(),
                        leaf["source"].as_str().unwrap(),
                        sites[id.as_str()]
                    )
                };
                let (bench, count) = testbench(leaf, &lines, location).map_err(context)?;
                fs::write(cwd.join("bench.sv"), bench).map_err(super::output_error)?;
                self.compile(
                    cwd,
                    &[
                        "-g2012",
                        "-s",
                        "XumiBindBench",
                        "-o",
                        "sim",
                        &bound,
                        "bench.sv",
                    ],
                    &models,
                )
                .map_err(context)?;
                let run = checked(
                    Command::new(&self.runtime).arg("sim").current_dir(cwd),
                    LIMIT,
                )
                .map_err(|e| context(format!("E_SIM: {e}")))?;
                let marker = format!("XUMI_BIND_OK {count}");
                if !String::from_utf8_lossy(&run.stdout)
                    .lines()
                    .any(|line| line == marker)
                {
                    return Err(context(format!("E_SIM: missing {marker}")));
                }
                fs::remove_file(cwd.join("sim")).map_err(super::output_error)?;
                cases.insert(id.clone(), count);
            }
        }
        for (id, count) in cases {
            report["definitions"][id]["verification"] =
                json!({"status":"passed","cases":count,"rtl":["v","sv"]});
        }
        report["physical_verification"] = json!("passed");
        report["icarus"] = json!({"iverilog":self.compiler,"vvp":self.runtime});
        Ok(())
    }
}

fn packed(terms: &[String]) -> String {
    format!("{{{}}}", terms.join(", "))
}

fn testbench(leaf: &Value, lines: &[&str], location: &Value) -> Result<(String, u64), String> {
    let inputs = leaf["inputs"].as_object().unwrap();
    let outputs = leaf["outputs"].as_object().unwrap();
    let clocked = leaf["behavior"].get("clock").is_some();
    let bits = inputs.values().map(|w| w.as_u64().unwrap()).sum::<u64>()
        + leaf["state_bits"].as_u64().unwrap()
        - u64::from(clocked);
    if bits > MAX_BITS {
        return Err(format!(
            "E_SIM: exhaustive verification requires <= {MAX_BITS} bits, got {bits}"
        ));
    }
    let cases = 1u64 << bits;

    // Only the testbench copy gets a different name. The actual DUT comes
    // unchanged from the complete bound file used by the customer.
    let module = location["name"].as_str().unwrap();
    let first = location["line"].as_u64().unwrap() as usize - 1;
    let original = &lines[first..];
    let last = original
        .iter()
        .position(|line| *line == "endmodule")
        .ok_or("E_SIM: missing logical module boundary")?;
    let header = original[0]
        .strip_prefix(&format!("module {module}("))
        .ok_or("E_SIM: inconsistent logical source map")?;
    let mut code = format!(
        "module XumiBindReference({header}\n{}\nmodule XumiBindBench;\ninteger i;\n",
        original[1..=last].join("\n")
    );
    let pin = |name: &str| leaf["ports"][name].as_str().unwrap();
    let mut stimuli = BTreeMap::new();
    let mut pins = Vec::new();
    for (index, (key, width)) in inputs.iter().enumerate() {
        let name = format!("s{index}");
        writeln!(code, "reg [{}:0] {name};", width.as_u64().unwrap() - 1).unwrap();
        pins.push(format!(".{}({name})", pin(key)));
        stimuli.insert(key.as_str(), name);
    }
    for (tag, unit) in [("reference", "XumiBindReference"), ("actual", module)] {
        let mut ports = pins.clone();
        for (n, (key, width)) in outputs.iter().enumerate() {
            writeln!(code, "wire [{}:0] {tag}{n};", width.as_u64().unwrap() - 1).unwrap();
            ports.push(format!(".{}({tag}{n})", pin(key)));
        }
        writeln!(code, "{unit} {tag}_dut({});", ports.join(", ")).unwrap();
    }
    let (sample, arguments) = if clocked {
        ("case=%0d pulse=%0d phase=%s", "i,pulse_number,phase")
    } else {
        ("case=%0d", "i")
    };
    let mut checks = String::new();
    for (n, key) in outputs.keys().enumerate() {
        writeln!(
            checks,
            r#"if ((^reference{n} === 1'bx) || reference{n} !== actual{n})
        $fatal(1,"{sample} {key} expected=%b actual=%b",{arguments},reference{n},actual{n});"#
        )
        .unwrap();
    }
    let stimulus = if clocked {
        clocked_cases(&mut code, leaf, &stimuli, bits, &checks)
    } else {
        let mut apply = String::new();
        if !stimuli.is_empty() {
            let inputs = packed(&stimuli.into_values().collect::<Vec<_>>());
            writeln!(apply, "{inputs} = i;").unwrap();
        }
        format!("{apply}#1;\n{checks}")
    };
    writeln!(
        code,
        r#"initial begin
for (i=0; i<{cases}; i=i+1) begin
{stimulus}
end
$display("XUMI_BIND_OK %0d",i);
$finish;
end
endmodule"#
    )
    .unwrap();
    Ok((code, cases))
}

fn clocked_cases(
    code: &mut String,
    leaf: &Value,
    stimuli: &BTreeMap<&str, String>,
    bits: u64,
    checks: &str,
) -> String {
    let b = &leaf["behavior"];
    let clk = &stimuli[b["clock"].as_str().unwrap()];
    let rst = &stimuli[b["reset"].as_str().unwrap()];
    let active = u64::from(b["edge"] == "rising");
    let reset = u64::from(b["polarity"] == "high");
    let depth = leaf["latency"].as_u64().unwrap();
    let state = leaf["state_bits"].as_u64().unwrap();
    let width = state / depth;
    let mut data = Vec::new();
    let mut initial = Vec::new();
    let mut observed = Vec::new();
    for (n, (name, size)) in leaf["outputs"].as_object().unwrap().iter().enumerate() {
        let lane = if b["kind"] == "register" {
            b
        } else {
            &b["lanes"][name]
        };
        data.push(stimuli[lane["data"].as_str().unwrap()].clone());
        initial.push(format!("{size}'d{}", lane["reset_value"]));
        observed.push(format!("reference{n}"));
    }
    let data = packed(&data);
    let initial = packed(&initial);
    let observed = packed(&observed);
    let mut controls = vec![rst.clone()];
    let mut assert_enable = String::new();
    let enable = if let Some(port) = b["enable"].as_str() {
        let en = &stimuli[port];
        controls.push(en.clone());
        assert_enable = format!("{en} = 1;");
        en.as_str()
    } else {
        "1'b1"
    };
    controls.push(data.clone());
    let apply = packed(&controls);
    let advance = format!("{rst} = {}; {assert_enable}", 1 - reset);
    // Probe while held active, and again on the inactive edge. This catches
    // transparent and asynchronous models that agree at the next active edge.
    writeln!(
        code,
        r#"integer j, pulse_number;
reg [{msb}:0] history;
task sample(input string phase);
begin
    if ({observed} !== history[{msb}:{low}])
        $fatal(1,"case=%0d pulse=%0d phase=%s Xumi history=%b output=%b",i,pulse_number,phase,history,{observed});
    {checks}
end
endtask
task pulse(input known);
begin
    #1; if (known) sample("before");
    if ({rst} == {reset}) history = {{{depth}{{{initial}}}}};
    else if ({enable}) history = (history << {width}) | {data};
    {clk} = {active}; #1; sample("after");
    {apply} = ~{apply}; #1; sample("hold");
    {clk} = {inactive}; #1; sample("return");
    pulse_number = pulse_number + 1;
end
endtask"#,
        msb = state - 1,
        low = state - width,
        inactive = 1 - active
    )
    .unwrap();
    // Load every old state, apply a transition, drain all hidden stages.
    format!(
        r#"pulse_number = 0;
{clk} = {inactive}; {rst} = {reset}; {data} = 0; {assert_enable}
pulse(0);
for (j=0; j<{depth}; j=j+1) begin
    {advance} {data} = i >> ({bits} - (j+1)*{width});
    pulse(1);
end
if (history !== i[{msb}:{low}]) $fatal(1,"failed to load case=%0d",i);
{apply} = i; pulse(1);
for (j=1; j<{depth}; j=j+1) begin
    {advance} {data} = 0; pulse(1);
end"#,
        msb = bits - 1,
        low = bits - state,
        inactive = 1 - active
    )
}
