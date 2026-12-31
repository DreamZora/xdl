//! Resolve the same logical probes in two independent implementations. Only
//! compiler-produced Verilog identifiers are ever placed in the testbench.
use super::*;

fn canonical(path: &str) -> Result<String> {
    let mut rest = path;
    let mut name = String::new();
    while let Some((prefix, tail)) = rest.split_once('[') {
        let (index, suffix) = tail
            .split_once(']')
            .ok_or_else(|| format!("invalid coordinate in {path}"))?;
        if index.is_empty()
            || (index.starts_with('0') && index.len() > 1)
            || !index.bytes().all(|c| c.is_ascii_digit())
        {
            return Err(format!("invalid coordinate in {path}"));
        }
        name.push_str(prefix);
        name.push_str(if prefix.is_empty() { "$" } else { "$gen$" });
        name.push_str(index);
        rest = suffix;
    }
    name.push_str(rest);
    Ok(name)
}

fn name(entry: &Value) -> Result<&str> {
    entry["v"]["name"]
        .as_str()
        .ok_or_else(|| "missing physical name in RTL map".into())
}

fn resolve(map: &Value, top: &str, path: &str) -> Result<(Value, String)> {
    let mut parts = path.split('.');
    let fail =
        || format!("unknown probe {path:?}, expected {top}.<signal> or {top}.<instance>.<signal>");
    if parts.next() != Some(top) {
        return Err(fail());
    }
    let pin = parts.next_back().ok_or_else(fail)?;
    let mut symbol = top;
    let mut unit = &map["definitions"][symbol];
    let mut physical = "dut".to_string();
    for alias in parts {
        let child = &unit["instances"][alias];
        symbol = child["definition"].as_str().ok_or_else(fail)?;
        write!(physical, ".{}", name(child)?).unwrap();
        unit = &map["definitions"][symbol];
    }
    let signal = &unit["signals"][pin];
    let width = signal["msb"].as_u64().ok_or_else(fail)? + 1;
    write!(physical, ".{}", name(signal)?).unwrap();
    let mut info = signal["source"].clone();
    info["definition"] = json!(symbol);
    info["file"] = unit["source"].clone();
    info["width"] = json!(width);
    info["role"] = signal["role"].clone();
    Ok((info, physical))
}

pub(super) struct Capture<'a> {
    requested: &'a [String],
    pub paths: Vec<String>,
    signals: Value,
    samples: Vec<Value>,
    external: Option<External>,
}

impl<'a> Capture<'a> {
    pub(super) fn new(files: &Files, build: &Build, check: &'a Check) -> Result<Self> {
        let requested = &check.probes;
        let paths = requested
            .iter()
            .map(|s| canonical(s))
            .collect::<Result<Vec<_>>>()?;
        let mut signals = json!({});
        let mut external = None;
        if !paths.is_empty() {
            let map = build
                .rtl_map(false, true)
                .map_err(|e| files.diagnostic(e))?;
            let mut refs = vec![];
            for (path, label) in paths.iter().zip(requested) {
                let (info, physical) = resolve(&map, &build.top, path)?;
                signals[label] = info;
                refs.push(physical);
            }
            if matches!(
                check.mode,
                Mode::Samples {
                    icarus: Some(_),
                    ..
                }
            ) {
                let top = Interface::new(build)?;
                let unit = &map["definitions"][&build.top];
                external = Some(External::new(top, unit, refs)?);
            }
        }
        Ok(Self {
            requested,
            paths,
            signals,
            samples: vec![],
            external,
        })
    }

    pub(super) fn record(
        &mut self,
        index: usize,
        inputs: &Values,
        before: Option<&Observed>,
        after: &Observed,
    ) -> Result<()> {
        if self.paths.is_empty() {
            return Ok(());
        }
        let mut row = json!({"sample":index,"before":null});
        for (phase, pins) in [("before", before), ("after", Some(after))] {
            let Some(pins) = pins else { continue };
            let mut probe = json!({});
            for (key, label) in self.paths.iter().zip(self.requested) {
                probe[label] = pins[key].as_ref().map(number).unwrap_or_default();
            }
            if let Some(external) = self.external.as_mut() {
                external.record(
                    inputs,
                    pins,
                    phase,
                    &self.paths,
                    self.requested,
                    &self.signals,
                )?;
            }
            row[phase] = probe;
        }
        self.samples.push(row);
        Ok(())
    }

    pub(super) fn finish(
        self,
        files: &Files,
        build: &Build,
        check: &Check,
        engine: &str,
    ) -> Result<Value> {
        let mut engine = engine;
        if let (
            Some(external),
            Mode::Samples {
                icarus: Some((iverilog, vvp)),
                ..
            },
        ) = (self.external, &check.mode)
        {
            let rtl = build
                .rtl("v", false, false)
                .map_err(|e| files.diagnostic(e))?;
            external.verify(&rtl, iverilog, vvp)?;
            engine = "iverilog";
        }
        Ok(json!({"engine":engine,"signals":self.signals,"samples":self.samples}))
    }
}

struct External {
    top: Interface,
    dut: String,
    display: String,
    width: usize,
    stimulus: String,
    expected: Vec<String>,
}

impl External {
    fn new(top: Interface, unit: &Value, refs: Vec<String>) -> Result<Self> {
        let clock = top.clock.as_ref().unwrap();
        let pins = &unit["signals"];
        let width = top.inputs.values().sum::<usize>() - 1;
        let mut connections = vec![format!(".{}(clk)", name(&pins[clock])?)];
        let mut end = width;
        for (pin, size) in &top.inputs {
            if pin != clock {
                connections.push(format!(
                    ".{}(data[{}:{}])",
                    name(&pins[pin])?,
                    end - 1,
                    end - size
                ));
                end -= size;
            }
        }
        let public = top
            .inputs
            .keys()
            .chain(top.outputs.keys())
            .map(|pin| Ok(format!("dut.{}", name(&pins[pin])?)))
            .collect::<Result<Vec<_>>>()?;
        let dut = format!("{} dut({});", name(unit)?, connections.join(", "));
        let display = format!(
            "$display(\"%b %b\", {{{}}}, {{{}}});",
            public.join(", "),
            refs.join(", ")
        );
        Ok(Self {
            top,
            dut,
            display,
            width,
            stimulus: String::new(),
            expected: vec![],
        })
    }

    fn record(
        &mut self,
        inputs: &Values,
        pins: &Observed,
        phase: &str,
        paths: &[String],
        labels: &[String],
        signals: &Value,
    ) -> Result<()> {
        let mut line = String::new();
        for (pin, width) in &self.top.inputs {
            if Some(pin) == self.top.clock.as_ref() {
                line.push(if phase == "after" { '1' } else { '0' });
            } else {
                write!(line, "{:0width$b}", inputs[pin]).unwrap();
                if phase == "after" {
                    write!(self.stimulus, "{:0width$b}", inputs[pin]).unwrap();
                }
            }
        }
        if phase == "after" {
            self.stimulus.push('\n');
        }
        for (pin, width) in &self.top.outputs {
            write!(line, "{:0width$b}", pins[pin].as_ref().unwrap()).unwrap();
        }
        line.push(' ');
        for (pin, label) in paths.iter().zip(labels) {
            let width = signals[label]["width"].as_u64().unwrap() as usize;
            let value = pins[pin]
                .as_ref()
                .ok_or_else(|| format!("unknown internal signal {pin}"))?;
            write!(line, "{value:0width$b}").unwrap();
        }
        self.expected.push(line);
        Ok(())
    }

    fn verify(self, rtl: &str, iverilog: &str, vvp: &str) -> Result<()> {
        let work = Work::new()?;
        work.write("dut.v", rtl)?;
        work.write("inputs.txt", &self.stimulus)?;
        let count = self.stimulus.lines().count();
        let last = count - 1;
        let msb = self.width - 1;
        let Self { dut, display, .. } = self;
        work.write(
            "tb.v",
            &format!(
                "module xumi_probe;
    reg clk;
    reg [{msb}:0] data;
    reg [{msb}:0] rows[0:{last}];
    integer i;
    {dut}
    initial begin
        $readmemb(\"inputs.txt\", rows);
        clk = 0;
        for (i = 0; i < {count}; i = i+1) begin
            data = rows[i];
            #1; if (i > 0) {display}
            #1; clk = 1;
            #1; {display}
            #1; clk = 0;
        end
    end
endmodule
"
            ),
        )?;
        let timeout = Duration::from_secs(60);
        work.command(
            iverilog,
            &["-g2005", "-s", "xumi_probe", "-o", "sim", "dut.v", "tb.v"],
            timeout,
        )?;
        let output = work.command(vvp, &["sim"], timeout)?;
        let mut rows = output.lines();
        for (i, want) in self.expected.iter().enumerate() {
            let actual = rows.next().ok_or("incomplete Icarus output")?;
            if actual != want {
                let phase = if i % 2 == 0 { "after" } else { "before" };
                return Err(format!(
                    "Icarus trace mismatch at sample {} {phase}: expected {want}, got {actual}",
                    i.div_ceil(2) + 1
                ));
            }
        }
        if rows.next().is_some() {
            return Err("unexpected trailing Icarus output".into());
        }
        Ok(())
    }
}
