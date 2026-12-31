//! Sample the model at the same edges as --sim. Neither implementation
//! supplies the expected output of the other one.
use super::{flow::Tools, put, Build, Clock, Inputs};
use num_bigint::BigUint;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fmt::Write;
use std::path::Path;
use xumi::ir::{Edge, Role, Type};

#[derive(Eq, PartialEq)]
struct Pin {
    name: String,
    width: usize,
    input: bool,
}

fn ports(build: &Build) -> Vec<Pin> {
    build
        .root()
        .design
        .signals
        .iter()
        .filter_map(|s| match s.role {
            Role::Input | Role::Output { .. } if s.ty != Type::Clock => Some(Pin {
                name: s.name.clone(),
                width: s.ty.width(),
                input: matches!(s.role, Role::Input),
            }),
            _ => None,
        })
        .collect()
}

pub(super) struct Bench {
    verilog: String,
    stimulus: String,
    expected: Vec<String>,
    output_names: Vec<String>,
    cycles: usize,
}

impl Bench {
    pub(super) fn new(
        inputs: &Inputs,
        old: &Build,
        new: &Build,
        clock: &Clock,
    ) -> Result<Self, String> {
        let pins = ports(old);
        if pins != ports(new)
            || old.top != new.top
            || !super::identifier(&old.top)
            || !pins.iter().any(|pin| pin.input)
            || !pins.iter().any(|pin| !pin.input)
        {
            return Err(
                "E_PHYSICAL_INTERFACE: expected the same top name, inputs and outputs".into(),
            );
        }
        for (side, build) in [("old", old), ("new", new)] {
            let plan = build.simulation_plan().map_err(super::diagnostic)?;
            if plan
                .design()
                .domains
                .values()
                .any(|d| d.edge != Edge::Rising || d.clock != clock.name)
            {
                return Err("E_PHYSICAL_INTERFACE: expected a single rising clock".into());
            }
            crate::vectors::planned_to(plan, false, &inputs.vectors, std::io::sink())
                .map_err(|e| format!("E_PHYSICAL_VECTOR: {side}: {}", super::diagnostic(e)))?;
        }
        let mut bits = vec![clock.name.clone()];
        let mut verilog = String::from("module xumi_bench;\nreg ck; integer f,n;\n");
        let mut ports = vec![format!(".\\{} (ck)", clock.name)];
        let mut drive = Vec::new();
        let mut observe = Vec::new();
        for (i, pin) in pins.iter().enumerate() {
            for bit in 0..pin.width {
                bits.push(if pin.width == 1 {
                    pin.name.clone()
                } else {
                    format!("{}[{bit}]", pin.name)
                });
            }
            let kind = if pin.input { "reg" } else { "wire" };
            writeln!(verilog, "{kind} [{}:0] p{i};", pin.width - 1).unwrap();
            ports.push(format!(".\\{} (p{i})", pin.name));
            let list = if pin.input { &mut drive } else { &mut observe };
            list.push(format!("p{i}"));
        }
        bits.sort();
        if bits.iter().ne(inputs.pins.keys()) {
            return Err("E_PHYSICAL_PIN: pins must constrain every port bit exactly once".into());
        }
        let fmt = vec!["%h"; drive.len()].join(" ");
        let outputs = vec!["%b"; observe.len()].join(" ");
        let probes = observe.join(",");
        writeln!(
            verilog,
            r#"\{} dut({});
initial begin
  f=$fopen("stimulus.txt","r");
  #2 ck=0; n=0;
  while ($fscanf(f,"{fmt}",{})=={}) begin
    #10 n=n+1;
    if (n>1) $display("%0d before {outputs}",n,{probes});
    #10 ck=1;
    #10 $display("%0d after {outputs}",n,{probes});
    #10 ck=0;
  end
  $display("END %0d",n);
end
endmodule"#,
            old.top,
            ports.join(","),
            drive.join(","),
            drive.len()
        )
        .unwrap();
        let mut stimulus = String::new();
        let mut expected = Vec::new();
        let mut cycles = 0;
        for line in inputs.vectors.lines().filter(|s| !s.trim().is_empty()) {
            cycles += 1;
            // The interpreter checked keys, integer ranges, edge order
            // and supplied values. Here we require full observations.
            let row: Value = serde_json::from_str(line).map_err(|e| e.to_string())?;
            let words =
                |field: &str, input: bool| -> Result<String, String> {
                    pins.iter()
                        .filter(|p| p.input == input)
                        .map(|p| {
                            let word = row[field][&p.name].to_string().parse::<BigUint>().map_err(
                                |_| {
                                    format!(
                                        "E_PHYSICAL_VECTOR: missing {field}.{} at sample {cycles}",
                                        p.name
                                    )
                                },
                            )?;
                            Ok(if input {
                                format!("{word:x}")
                            } else {
                                format!("{word:0width$b}", width = p.width)
                            })
                        })
                        .collect::<Result<Vec<_>, _>>()
                        .map(|words| words.join(" "))
                };
            writeln!(stimulus, "{}", words("inputs", true)?).unwrap();
            if cycles > 1 {
                expected.push(format!("{cycles} before {}", words("before", false)?));
            }
            expected.push(format!("{cycles} after {}", words("expect", false)?));
        }
        expected.push(format!("END {cycles}"));
        Ok(Self {
            verilog,
            stimulus,
            expected,
            output_names: pins
                .into_iter()
                .filter(|p| !p.input)
                .map(|p| p.name)
                .collect(),
            cycles,
        })
    }

    pub(super) fn simulate(
        &self,
        path: &Path,
        tools: &Tools,
        define: &str,
        stage: &str,
        cells: &BTreeMap<String, i64>,
    ) -> Result<Value, String> {
        put(&path.join("bench.v"), &self.verilog)?;
        put(&path.join("stimulus.txt"), &self.stimulus)?;
        put(&path.join("cells.v"), &tools.model)?;
        let code = format!("{stage}.vvp");
        tools.run(
            path,
            "iverilog",
            &[
                "-g2005",
                &format!("-D{define}"),
                "-s",
                "xumi_bench",
                "-o",
                &code,
                &format!("{stage}.v"),
                "cells.v",
                "bench.v",
            ],
            &format!("{stage}.compile"),
        )?;
        let program = super::text(&path.join(&code))?;
        let mut scopes = BTreeMap::<&str, i64>::new();
        for line in program.lines() {
            if let Some((_, value)) = line.split_once(".scope module, ") {
                if let Some(kind) = value.split('"').nth(3) {
                    *scopes.entry(kind).or_default() += 1;
                }
            }
        }
        for (kind, n) in cells {
            if scopes.get(kind.as_str()) != Some(n) {
                return Err(format!(
                    "E_PHYSICAL_MODEL: expected {n} instances of {kind}, found {:?}",
                    scopes.get(kind.as_str())
                ));
            }
        }
        let trace = tools.run(path, "vvp", &[&code], stage)?;
        let mut lines = trace.lines();
        for expected in &self.expected {
            let actual = lines.next().unwrap_or("<eof>");
            if expected != actual {
                let signal = self
                    .output_names
                    .iter()
                    .zip(expected.split_whitespace().skip(2))
                    .zip(actual.split_whitespace().skip(2))
                    .find_map(|((pin, a), b)| (a != b).then_some(pin.as_str()))
                    .unwrap_or("trace");
                return Err(format!(
                    "E_PHYSICAL_REPLAY: {stage}.{signal}: expected {expected}, got {actual}"
                ));
            }
        }
        if let Some(extra) = lines.next() {
            return Err(format!(
                "E_PHYSICAL_REPLAY: {stage}: unexpected output after last sample: {extra}"
            ));
        }
        Ok(
            json!({"cycles":self.cycles,"observations":self.expected.len()-1,"engine":"iverilog/vvp"}),
        )
    }
}
