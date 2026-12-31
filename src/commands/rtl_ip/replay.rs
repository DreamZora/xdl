//! Use the same sampled inputs in the interpreter, external RTL and netlist.
//! For an RTL-only design the caller supplies every expected observation.
use super::{
    model::{Interface, Model},
    tools::Work,
    Params,
};
use crate::vectors::{numbers, Pin, Pins, Row};
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::fmt::Write;

#[derive(serde::Deserialize)]
struct Frame {
    before: Option<Pins>,
    after: Pins,
}

fn validate(sample: usize, pins: &Pins, ports: &[(&str, usize)]) -> Result<(), String> {
    if pins.0.len() != ports.len() {
        return Err(format!(
            "E_VECTOR: sample {sample}: expected {ports:?}, got {:?}",
            pins.0.keys()
        ));
    }
    for &(name, width) in ports {
        if !pins.0.get(name).is_some_and(|n| n.bits() <= width as u64) {
            return Err(format!(
                "E_VECTOR: sample {sample}: expected {name} on {width} bits"
            ));
        }
    }
    Ok(())
}

fn vectors(
    text: &str,
    model: Option<&Model>,
    interface: &Interface,
) -> Result<Vec<(Pins, Frame)>, String> {
    let trace = model
        .map(|m| m.replay(text))
        .transpose()?
        .unwrap_or_default();
    let mut lines = trace.split(|b| *b == b'\n');
    let mut rows = Vec::new();
    for (i, line) in text.lines().enumerate() {
        let n = i + 1;
        if !line.trim_start().starts_with('{') {
            return Err(format!("E_VECTOR: sample {n}: expected a JSON object"));
        }
        let row: Row =
            serde_json::from_str(line).map_err(|e| format!("E_VECTOR: sample {n}: {e}"))?;
        if i == 0
            && interface
                .reset
                .as_ref()
                .is_some_and(|pin| row.inputs.0.get(pin) != Some(&1u8.into()))
        {
            return Err("E_VECTOR: sample 1 must assert reset".into());
        }
        let frame = if model.is_some() {
            serde_json::from_slice(lines.next().ok_or("E_MODEL: no observation")?)
                .map_err(|e| format!("E_MODEL: sample {n}: {e}"))?
        } else {
            Frame {
                before: row.before,
                after: row
                    .expect
                    .ok_or_else(|| format!("E_VECTOR: sample {n}: --cosim requires expect"))?,
            }
        };
        if frame.before.is_some() != (i != 0 && interface.clock.is_some()) {
            return Err(format!(
                "E_VECTOR: sample {n}: supply before only for clocked samples after the first"
            ));
        }
        rows.push((row.inputs, frame));
    }
    if rows.is_empty() {
        return Err("E_VECTOR: empty input".into());
    }
    Ok(rows)
}

fn bench(top: &str, params: &Params, interface: &Interface, count: usize) -> String {
    let mut source = "module XumiIpBench;\n".to_owned();
    let mut connections = Vec::new();
    let mut inputs = Vec::new();
    let mut outputs = Vec::new();
    let mut width = 0;
    let mut init = String::new();
    let mut edge = String::new();
    let mut fall = String::new();
    for (i, (name, port)) in interface.ports.iter().enumerate() {
        let wire = format!("pin{i}");
        let kind = if port.direction == "input" {
            if Some(name) == interface.clock.as_ref() {
                init = format!("{wire}=0;");
                edge = format!("{wire}=1; #1;");
                fall = format!("{wire}=0; #1;");
            } else {
                inputs.push(wire.clone());
                width += port.width;
            }
            "reg"
        } else {
            outputs.push(wire.clone());
            "wire"
        };
        writeln!(source, "{kind} [{}:0] {wire};", port.width - 1).unwrap();
        // Escaped names handle the union of Verilog and SV keywords.
        connections.push(format!(".\\{name} ({wire})"));
    }
    let args = if params.is_empty() {
        String::new()
    } else {
        let values = params
            .iter()
            .map(|(name, value)| format!(".\\{name} ({value})"))
            .collect::<Vec<_>>();
        format!(" #({})", values.join(", "))
    };
    let inputs = inputs.join(", ");
    let outputs = outputs.join(", ");
    let before = if interface.clock.is_some() {
        format!("if(n) $display(\"Xumi %0d before %b\",n+1,{{{outputs}}});")
    } else {
        String::new()
    };
    let bindings = connections.join(", ");
    write!(
        source,
        r#"{top}{args} dut({bindings});
reg [{hi}:0] rows[0:{end}];
integer n;
initial begin
  $readmemb("pins.txt",rows);
  {init}
  for(n=0;n<{count};n=n+1) begin
    {{{inputs}}}=rows[n]; #1;
    {before}
    {edge}
    $display("Xumi %0d after %b",n+1,{{{outputs}}});
    {fall}
  end
  $finish;
end
endmodule
"#,
        hi = width - 1,
        end = count - 1
    )
    .unwrap();
    source
}

fn observe(work: &Work, top: &str, files: &[&str], params: &Params) -> Result<String, String> {
    let flags = params
        .iter()
        .map(|(key, value)| format!("-P{top}.{key}={value}"))
        .collect::<Vec<_>>();
    let mut check = vec!["-g2012", "-s", top, "-tnull", "-Minclude=includes"];
    check.extend(flags.iter().map(String::as_str));
    check.extend_from_slice(files);
    let compiler = &work.args.iverilog;
    work.invoke(compiler, &check)?;
    let includes = std::fs::read_to_string(work.dir.join("includes"))
        .map_err(|e| format!("E_TOOL: includes: {e}"))?;
    if let Some(file) = includes.lines().next() {
        return Err(format!("E_LOCK: undeclared simulation include {file:?}"));
    }
    let mut command = vec!["-g2012", "-s", "XumiIpBench", "-o", "sim", "bench.sv"];
    command.extend_from_slice(files);
    work.invoke(compiler, &command)?;
    work.invoke(&work.args.vvp, &["sim"])
}

pub(super) fn compare(
    work: &Work,
    top: &str,
    params: &Params,
    interface: &Interface,
    model: Option<&Model>,
    text: &str,
    report: &mut Value,
) -> Result<(), String> {
    let rows = vectors(text, model, interface)?;
    let pins = |direction: &str| {
        interface
            .ports
            .iter()
            .filter(|(name, port)| {
                port.direction == direction && Some(*name) != interface.clock.as_ref()
            })
            .map(|(name, port)| (name.as_str(), port.width))
            .collect::<Vec<_>>()
    };
    let inputs = pins("input");
    let outputs = pins("output");
    if inputs.is_empty() || outputs.is_empty() {
        return Err("E_MODEL: replay requires data inputs and outputs".into());
    }
    let mut data = String::new();
    for (i, (input, frame)) in rows.iter().enumerate() {
        validate(i + 1, input, &inputs)?;
        validate(i + 1, &frame.after, &outputs)?;
        if let Some(before) = &frame.before {
            validate(i + 1, before, &outputs)?;
        }
        for &(name, width) in &inputs {
            write!(data, "{:0width$b}", input.0[name]).unwrap();
        }
        data.push('\n');
    }
    work.write("pins.txt", data)?;
    work.write("bench.sv", bench(top, params, interface, rows.len()))?;
    let mut files = work.files.iter().map(String::as_str).collect::<Vec<_>>();
    if model.is_some() {
        files.push("bound.v");
    }
    let rtl = observe(work, top, &files, params)?;
    // The synthesized top is already specialized and has no parameters.
    if !params.is_empty() {
        work.write(
            "bench.sv",
            bench(top, &Params::new(), interface, rows.len()),
        )?;
    }
    let synth = observe(work, top, &["net.v"], &Params::new())?;
    let samples = |line: &&str| line.starts_with("Xumi ");
    let mut views = [
        ("rtl", rtl.lines().filter(samples)),
        ("synth", synth.lines().filter(samples)),
    ];
    let width: usize = outputs.iter().map(|(_, w)| w).sum();
    for (i, (input, frame)) in rows.iter().enumerate() {
        let n = i + 1;
        for (phase, expected) in frame
            .before
            .iter()
            .map(|pins| ("before", pins))
            .chain([("after", &frame.after)])
        {
            let prefix = format!("Xumi {n} {phase} ");
            for (view, lines) in &mut views {
                let mut bits = lines
                    .next()
                    .and_then(|s| s.strip_prefix(&prefix))
                    .filter(|s| {
                        s.len() == width
                            && s.bytes().all(|c| matches!(c, b'0' | b'1' | b'x' | b'z'))
                    })
                    .ok_or_else(|| format!("E_TOOL: {view}: incomplete sample {n} {phase}"))?;
                for &(signal, w) in &outputs {
                    let (value, rest) = bits.split_at(w);
                    bits = rest;
                    let actual = BigUint::parse_bytes(value.as_bytes(), 2);
                    let wanted = &expected.0[signal];
                    if actual.as_ref() != Some(wanted) {
                        let inputs = numbers(&input.0);
                        let got = actual
                            .as_ref()
                            .map(Pin::json)
                            .unwrap_or_else(|| json!(value));
                        report["first"] = json!({"sample":n,"phase":phase,"signal":signal,"view":view,
                            "expected":wanted.json(),"actual":got,"inputs":inputs});
                        report["status"] = json!("mismatch");
                        return Ok(());
                    }
                }
            }
        }
    }
    if views.iter_mut().any(|(_, v)| v.next().is_some()) {
        return Err("E_TOOL: extra output samples".into());
    }
    report["samples"] = json!(rows.len());
    report["status"] = json!(if model.is_some() {
        "sampled"
    } else {
        "external_sampled"
    });
    Ok(())
}
