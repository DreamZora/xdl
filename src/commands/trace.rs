//! Trace a logical bit through an elaborated design or an exported public IR.
//! Static candidates and measured upstream replay are separate queries.
mod dynamic;
mod graph;
mod query;
mod timeline;

use crate::{read_source, DesignArgs};
pub(crate) use graph::Graph;
use num_bigint::BigUint;
pub(crate) use query::Options;
use serde_json::{json, Value};
use std::fmt::Write;
use std::process::ExitCode;
use xumi::project::Build;

const HELP: &str = "Usage: xumi trace TOP.xum|IR.json [design options] [--netmap MAP.json]
       (--path [Top.instance.]SIGNAL --sample N [--phase before|after]
         [--expected WORD --actual WORD] | --mismatch FILE)
       [--edge rising|falling] [--bit N] [--direction upstream|downstream]
       [--history 0..32] [--limit 1..4096] [--json]
       xumi trace TOP.xum [design options] (--sim VECTORS | --events EVENTS)
       (--path SIGNAL --sample N [--phase before|after] | --mismatch FILE)
       [--reference WRITES.json] [--history 0..32] [--bit N] [--limit 1..4096] [--json]
With stimuli, replay through sample or event N and inspect selected upstream data.
Reference entries require path, sample and value for each intended write.
Otherwise trace static candidates. Samples start at 1; bits at 0.
WORD is an unsigned integer, 0b...x pattern or {\"value\":N,\"known\":MASK}.
--mismatch reads E_MISMATCH or the first difference in an assist --compact report.
Use source input to verify a saved netmap against the full build. Exported IR can
only check shared structural fields. Use xumi assist --events for explicit clocks.";

fn integer(n: &BigUint) -> Value {
    Value::Number(n.to_string().parse().expect("unsigned decimal"))
}

pub(crate) fn trace_pin(
    build: &Build,
    pin: &str,
    sample: usize,
    phase: &str,
    edge: &str,
    diff: Option<(&BigUint, &BigUint)>,
) -> Result<Value, String> {
    let words = diff.map(|(a, b)| (integer(a), integer(b)));
    Graph::new(&build.dump(), None, None)?.trace(
        pin,
        sample,
        phase,
        Options {
            edge: (!edge.is_empty()).then_some(edge),
            expected: words.as_ref().map(|v| &v.0),
            actual: words.as_ref().map(|v| &v.1),
            ..Default::default()
        },
    )
}

fn word(input: &str) -> Result<Value, String> {
    if input.starts_with("0b") {
        return Ok(json!(input));
    }
    if let Some(raw) = input.strip_prefix("0x") {
        return BigUint::parse_bytes(raw.as_bytes(), 16)
            .map(|v| integer(&v))
            .ok_or_else(|| format!("invalid hexadecimal word {input}"));
    }
    serde_json::from_str(input).map_err(|e| format!("expected a word: {e}"))
}

#[derive(serde::Deserialize)]
struct Mismatch {
    #[serde(rename = "index")]
    sample: usize,
    signal: String,
    phase: String,
    expected: Value,
    actual: Value,
    inputs: Option<Value>,
}

fn mismatch(input: &str, mode: Option<bool>) -> Result<Mismatch, String> {
    let events = mode == Some(true);
    const ERR: &str = "expected a matching E_MISMATCH diagnostic or compact review difference";
    if let Ok(data) = serde_json::from_str::<Value>(input) {
        let diag = data.get("diagnostic").unwrap_or(&data);
        let first = if diag["code"] == "E_MISMATCH" {
            &diag["event"]
        } else if data["format"] == "xumi-assist-v1" {
            &data["review"]["context"]["first"]
        } else {
            return Err(ERR.into());
        };
        if first["kind"] != if events { "event" } else { "sample" } {
            return Err(ERR.into());
        }
        return serde_json::from_value(first.clone()).map_err(|_| ERR.into());
    }
    let prefix = if events {
        "E_MISMATCH: event "
    } else {
        "E_MISMATCH: sample "
    };
    let (_, tail) = input.split_once(prefix).ok_or(ERR)?;
    let mut fields = tail.split_whitespace();
    let sample = fields.next().and_then(|n| n.parse().ok()).ok_or(ERR)?;
    let mut field = |prefix| {
        fields
            .next()
            .and_then(|n| n.strip_prefix(prefix))
            .ok_or(ERR)
    };
    let phase = if events {
        "after".to_owned()
    } else {
        field("phase=")?.to_owned()
    };
    let signal = field("signal=")?.to_owned();
    let expected = word(field("expected=")?)?;
    let actual = word(field("actual=")?)?;
    let inputs = field("inputs=")?;
    let valid = |v: &Value| v.is_number() || (events && v.is_null());
    if !valid(&expected) || !valid(&actual) || expected == actual {
        return Err(ERR.into());
    }
    Ok(Mismatch {
        sample,
        phase,
        signal,
        expected,
        actual,
        inputs: mode
            .map(|_| serde_json::from_str(inputs))
            .transpose()
            .map_err(|_| ERR)?,
    })
}

fn render(result: &Value) -> String {
    let mut s = format!(
        "query {}\n{} static candidates only (not proven causes), masks in hex\n",
        result["query"],
        result["direction"].as_str().unwrap()
    );
    for row in result["rows"].as_array().unwrap() {
        let via = if row["parent"].is_null() {
            "start".to_owned()
        } else {
            format!("#{} {}", row["parent"], row["via"].as_str().unwrap())
        };
        let (label, span) = if let Some(d) = row.get("driver") {
            (
                format!(
                    "{} {}",
                    d["kind"].as_str().unwrap(),
                    d["op"].as_str().unwrap_or("")
                ),
                d,
            )
        } else if let Some(b) = row.get("boundary") {
            (
                format!(
                    "{} {}",
                    b["mode"].as_str().unwrap(),
                    b["memory"].as_str().unwrap()
                ),
                &b["read"],
            )
        } else {
            (
                row.get("state")
                    .unwrap_or(&row["role"])
                    .as_str()
                    .unwrap()
                    .to_owned(),
                &row["declaration"],
            )
        };
        writeln!(
            s,
            "#{} ({via}) {} {} {} {}  {label} {}:{}:{}",
            row["id"],
            row["sample"],
            row["phase"].as_str().unwrap(),
            row["path"].as_str().unwrap(),
            row["bits"].as_str().unwrap(),
            span["file"].as_str().unwrap(),
            span["line"],
            span["column"]
        )
        .unwrap();
    }
    if result["stopped"] != json!([]) {
        writeln!(s, "stopped at {}", result["stopped"]).unwrap();
    }
    s
}

fn count(arg: &str, value: String) -> Result<usize, String> {
    value
        .parse()
        .map_err(|_| format!("expected a natural number for {arg}"))
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let file = args.next().ok_or(HELP)?;
    if matches!(file.as_str(), "--help" | "-h") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let mut design = DesignArgs::default();
    let mut has_options = false;
    let mut options = Options::default();
    let (mut path, mut sample, mut phase, mut mismatch_file) = (None, None, None, None);
    let (mut expected, mut actual, mut edge, mut map) = (None, None, None, None);
    let mut inputs = None;
    let mut stimulus = None;
    let mut reference = None;
    let mut direction = "upstream".to_owned();
    let mut machine = false;
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing argument after {arg}"))
        };
        match arg.as_str() {
            "--sim" | "--events" if stimulus.is_none() => {
                stimulus = Some((arg == "--events", take()?))
            }
            "--reference" if reference.is_none() => reference = Some(take()?),
            "--path" if path.is_none() => path = Some(take()?),
            "--sample" if sample.is_none() => sample = Some(count(&arg, take()?)?),
            "--phase" if phase.is_none() => phase = Some(take()?),
            "--edge" if edge.is_none() => edge = Some(take()?),
            "--direction" => direction = take()?,
            "--history" => options.history = count(&arg, take()?)?,
            "--limit" => options.limit = count(&arg, take()?)?,
            "--bit" if options.bit.is_none() => options.bit = Some(count(&arg, take()?)?),
            "--expected" if expected.is_none() => expected = Some(word(&take()?)?),
            "--actual" if actual.is_none() => actual = Some(word(&take()?)?),
            "--mismatch" if mismatch_file.is_none() => mismatch_file = Some(take()?),
            "--netmap" if map.is_none() => map = Some(take()?),
            "--json" => machine = true,
            _ => {
                if !design.option(&arg, take)? {
                    return Err(format!("unexpected argument {arg}\n{HELP}"));
                }
                has_options = true;
            }
        }
    }
    if let Some(name) = mismatch_file {
        if path.is_some()
            || sample.is_some()
            || phase.is_some()
            || expected.is_some()
            || actual.is_some()
        {
            return Err("--mismatch supplies the path, sample, phase, expected and actual".into());
        }
        let m = mismatch(&read_source(&name)?, stimulus.as_ref().map(|s| s.0))?;
        inputs = m.inputs;
        path = Some(m.signal);
        sample = Some(m.sample);
        phase = Some(m.phase);
        expected = Some(m.expected);
        actual = Some(m.actual);
    }
    let path = path.ok_or(HELP)?;
    let sample = sample.ok_or("--path requires --sample")?;
    let phase = phase.as_deref().unwrap_or("after");
    options.edge = edge.as_deref();
    options.expected = expected.as_ref();
    options.actual = actual.as_ref();
    options.direction = &direction;
    if let Some((events, input)) = stimulus {
        if !file.ends_with(".xum") || map.is_some() {
            return Err("measured trace requires a .xum source without --netmap".into());
        }
        let measured = dynamic::Stimulus {
            events,
            file: input,
            reference,
            inputs,
        };
        let result = measured.trace(&design.elaborate(file)?, &path, sample, phase, options)?;
        return crate::deliver(
            if machine {
                result
            } else {
                Value::String(dynamic::render(&result))
            },
            None,
            std::iter::empty(),
        );
    }
    if reference.is_some() {
        return Err("--reference requires --sim or --events".into());
    }
    let raw = map.as_deref().map(read_source).transpose()?;
    let saved = raw
        .as_deref()
        .map(xumi::SavedMap::parse)
        .transpose()
        .map_err(|e| format!("E_STALE_MAP: {e}"))?;
    let netmap: Option<Value> = raw
        .as_deref()
        .map(serde_json::from_str)
        .transpose()
        .map_err(|e| format!("E_STALE_MAP: {e}"))?;
    let result = if file.ends_with(".xum") {
        let build = design.elaborate(file)?;
        if let (Some(saved), Some(map)) = (saved, &netmap) {
            if !saved.direct() {
                return Err("E_STALE_MAP: expected xumi-netmap-v1".into());
            }
            saved
                .verify(&build, map["options"]["source_comments"] == true, false)
                .map_err(|e| format!("{}: {}", e.code, e.message))?;
        }
        if netmap.is_none() && options == Options::default() {
            trace_pin(&build, &path, sample, phase, "", None)?
        } else {
            Graph::new(&build.dump(), netmap.as_ref(), None)?
                .trace(&path, sample, phase, options)?
        }
    } else {
        if has_options {
            return Err("design options require a .xum source".into());
        }
        let ir =
            serde_json::from_str(&read_source(&file)?).map_err(|e| format!("{file}: E_IR: {e}"))?;
        Graph::new(&ir, netmap.as_ref(), None)?.trace(&path, sample, phase, options)?
    };
    crate::deliver(
        if machine {
            result
        } else {
            Value::String(render(&result))
        },
        None,
        std::iter::empty(),
    )
}
