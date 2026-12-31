//! Drive all input levels together and check exact four-state values after settling.
use super::contract::{indexed, object, Plan, Ports};
use num_bigint::BigUint;
use serde::{Deserialize, Deserializer};
use serde_json::{json, value::RawValue, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::fs::File;
use std::io::{self, BufRead, BufReader, BufWriter, Write};
use std::path::Path;

type Values<'a> = BTreeMap<String, &'a RawValue>;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Row<'a> {
    #[serde(borrow, deserialize_with = "indexed")]
    inputs: Values<'a>,
    #[serde(borrow, default, deserialize_with = "present")]
    expect: Option<Values<'a>>,
}

fn present<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Values<'de>>, D::Error> {
    indexed(d).map(Some)
}

fn bits(text: &str, width: usize) -> bool {
    text.len() == width && text.bytes().all(|b| matches!(b, b'0' | b'1' | b'x' | b'z'))
}

fn pack(values: &Values, ports: &Ports, output: bool) -> Result<String, String> {
    if values.len() != ports.len() {
        return Err(format!(
            "incomplete or unexpected {}",
            if output { "outputs" } else { "inputs" }
        ));
    }
    let mut result = String::new();
    for (name, width) in ports {
        let width = *width;
        let raw = values
            .get(name)
            .ok_or_else(|| format!("missing {name}"))?
            .get();
        let invalid = || format!("invalid {width}-bit value for {name}");
        if raw.bytes().all(|b| b.is_ascii_digit()) {
            if raw.len() > width {
                return Err(invalid());
            }
            let start = result.len();
            if let Ok(value) = raw.parse::<u64>() {
                write!(result, "{value:0width$b}").unwrap();
            } else {
                let value = raw.parse::<BigUint>().map_err(|_| invalid())?;
                write!(result, "{value:0width$b}").unwrap();
            }
            if result.len() - start != width {
                return Err(invalid());
            }
        } else if output && raw == "null" {
            result.extend(std::iter::repeat_n('x', width));
        } else if output && raw.starts_with('"') {
            let text: String = serde_json::from_str(raw).map_err(|_| invalid())?;
            if !bits(&text, width) {
                return Err(invalid());
            }
            result.push_str(&text);
        } else {
            return Err(invalid());
        }
    }
    Ok(result)
}

fn io_error(error: io::Error) -> String {
    error.to_string()
}

pub(super) fn prepare(plan: &Plan, path: &Path, work: &Path) -> Result<(String, Value), String> {
    let input = File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut vectors = BufReader::new(input);
    let mut hash = Sha256::new();
    let writer = |name: &str| {
        File::create(work.join(name))
            .map(BufWriter::new)
            .map_err(io_error)
    };
    let mut stimulus = writer("inputs.txt")?;
    let mut oracle = writer("oracle")?;
    let mut clocks = Vec::new();
    let mut data = Vec::new();
    let mut offset = 0;
    for (name, width) in &plan.inputs {
        if let Some(edge) = plan.clocks.get(name) {
            clocks.push((
                name,
                offset,
                if edge == "rising" { b'1' } else { b'0' },
                0usize,
            ));
        } else {
            data.push(offset..offset + width);
        }
        offset += width;
    }

    let mut line = Vec::new();
    let mut prior: Option<String> = None;
    let mut count = 0;
    loop {
        line.clear();
        if vectors.read_until(b'\n', &mut line).map_err(io_error)? == 0 {
            break;
        }
        hash.update(&line);
        count += 1;
        let check = count > plan.warmup;
        let at = |msg: String| format!("event {count}: {msg}");
        let row: Row = object(&line).map_err(at)?;
        let inputs = pack(&row.inputs, &plan.inputs, false).map_err(at)?;
        for (name, pos, active, checked) in &mut clocks {
            if inputs.as_bytes()[*pos] != *active {
                continue;
            }
            let previous = prior
                .as_deref()
                .ok_or_else(|| at(format!("initial clock level must be inactive: {name}")))?;
            if previous.as_bytes()[*pos] != *active {
                if data
                    .iter()
                    .any(|range| previous[range.clone()] != inputs[range.clone()])
                {
                    return Err(at(format!("data changed on active edge: {name}")));
                }
                *checked += usize::from(check);
            }
        }
        writeln!(stimulus, "{inputs}").map_err(io_error)?;
        prior = Some(inputs);
        match (check, row.expect) {
            (true, Some(values)) => {
                let expected = pack(&values, &plan.outputs, true).map_err(at)?;
                writeln!(oracle, "{expected}").map_err(io_error)?;
            }
            (false, None) => {}
            _ => return Err(at("expect is required exactly after warmup".into())),
        }
    }
    stimulus.flush().map_err(io_error)?;
    oracle.flush().map_err(io_error)?;
    if count != plan.events {
        return Err(format!("expected {} events, got {count}", plan.events));
    }
    let mut summary = json!({});
    for (name, _, _, checked) in clocks {
        if checked == 0 {
            return Err(format!("no checked edge: {name}"));
        }
        summary[name] = json!({"edge":plan.clocks[name],"checked":checked});
    }
    Ok((
        crate::commands::mapping::tools::hex(&hash.finalize()),
        summary,
    ))
}

fn width(ports: &Ports) -> usize {
    ports.iter().map(|(_, width)| width).sum()
}

pub(super) fn bench(plan: &Plan) -> String {
    let mut connections = Vec::new();
    for (bus, ports) in [("stimulus", &plan.inputs), ("observed", &plan.outputs)] {
        let mut high = width(ports);
        for (name, w) in ports {
            connections.push(format!(".\\{name} ({bus}[{}:{}])", high - 1, high - w));
            high -= w;
        }
    }
    format!(
        r#"`timescale 1ns/1ps
module xumi_replay_bench;
  reg [{hi}:0] stimulus;
  reg [{hi}:0] data [0:{last}];
  wire [{out}:0] observed;
  integer i;
  \{top} dut ({links});
  initial begin
    $readmemb("inputs.txt", data);
    for (i = 0; i < {n}; i = i+1) begin
      #10 stimulus = data[i];
      #10 $display("%0d %b", i+1, observed);
    end
    $finish(0);
  end
endmodule
"#,
        hi = width(&plan.inputs) - 1,
        out = width(&plan.outputs) - 1,
        last = plan.events - 1,
        top = plan.top,
        links = connections.join(", "),
        n = plan.events
    )
}

pub(super) fn compare(plan: &Plan, work: &Path, trace: &[u8]) -> Result<(usize, Value), String> {
    let width = width(&plan.outputs);
    let oracle = File::open(work.join("oracle")).map_err(io_error)?;
    let mut expected = BufReader::new(oracle).lines();
    let mut count = 0;
    let mut mismatches = 0;
    let mut first = Value::Null;
    let text = std::str::from_utf8(trace).map_err(|e| e.to_string())?;
    for line in text.lines() {
        count += 1;
        let invalid = || format!("bad simulator output at event {count}: {:.120}", line);
        let (index, sample) = line.split_once(' ').ok_or_else(invalid)?;
        if index != count.to_string() || !bits(sample, width) {
            return Err(invalid());
        }
        if count <= plan.warmup {
            continue;
        }
        let want = expected
            .next()
            .transpose()
            .map_err(io_error)?
            .filter(|s| s.len() == width)
            .ok_or_else(|| format!("missing reference at event {count}"))?;
        if want == sample {
            continue;
        }
        mismatches += 1;
        if first.is_null() {
            let mut offset = 0;
            for (port, bits) in &plan.outputs {
                let end = offset + bits;
                if want[offset..end] != sample[offset..end] {
                    first = json!({"event":count,"port":port,"expected":&want[offset..end],"actual":&sample[offset..end]});
                    break;
                }
                offset = end;
            }
        }
    }
    if count != plan.events || expected.next().is_some() {
        return Err(format!("incomplete trace: {count} events"));
    }
    Ok((mismatches, first))
}
