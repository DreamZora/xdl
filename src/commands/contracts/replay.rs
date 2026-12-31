//! The xumi-stream-prefix-v1 wire format is independent of session failure bundles.
//! Rebuild from local arguments only, never from paths or commands in the witness.
use super::{monitor, Options, Spec};
use crate::{read_source, vectors, Files};
use num_bigint::BigUint;
use serde::de::{self, Deserializer, MapAccess, Visitor};
use serde::Serialize;
use serde_json::{json, value::RawValue, Map, Value};
use sha2::{Digest, Sha256};
use std::{env, fs, io, num::NonZeroUsize};
use xumi::project::{Build, Project};
use xumi::sim::{ObservedBits, Values};

const FORMAT: &str = "xumi-stream-prefix-v1";
const LIMIT: usize = 100_000;

// Keep arbitrary-width JSON integers exact. Reject duplicate keys even in
// nested pin maps and saved evidence, before any data can be overwritten.
pub(in crate::commands) fn decode(text: &str) -> Result<Value, String> {
    struct Object(usize);
    impl<'de> Visitor<'de> for Object {
        type Value = Value;
        fn expecting(&self, fmt: &mut std::fmt::Formatter) -> std::fmt::Result {
            fmt.write_str("a JSON object")
        }
        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Value, A::Error> {
            let mut output = Map::new();
            while let Some((key, raw)) = map.next_entry::<String, &RawValue>()? {
                if output.contains_key(&key) {
                    return Err(de::Error::custom(format!("duplicate JSON key {key}")));
                }
                output.insert(key, read(raw.get(), self.0 + 1).map_err(de::Error::custom)?);
            }
            Ok(Value::Object(output))
        }
    }
    fn read(text: &str, depth: usize) -> serde_json::Result<Value> {
        if depth > 32 {
            return Err(de::Error::custom("contract JSON is too deeply nested"));
        }
        match text.as_bytes().first() {
            Some(b'{') => serde_json::Deserializer::from_str(text).deserialize_map(Object(depth)),
            Some(b'[') => serde_json::from_str::<Vec<&RawValue>>(text)?
                .into_iter()
                .map(|raw| read(raw.get(), depth + 1))
                .collect(),
            _ => serde_json::from_str(text),
        }
    }
    serde_json::from_str::<&RawValue>(text)
        .and_then(|raw| read(raw.get(), 0))
        .map_err(|e| e.to_string())
}

fn hex_digest(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut text = String::with_capacity(64);
    for byte in Sha256::digest(bytes) {
        write!(&mut text, "{byte:02x}").unwrap();
    }
    text
}

fn digest(value: &(impl Serialize + ?Sized)) -> String {
    let bytes = serde_json::to_vec(value).expect("serializable witness");
    hex_digest(&bytes)
}

fn executable() -> Result<String, String> {
    // Minimal isolated file systems can omit /proc. An explicit executable
    // path still identifies the compiler without searching for tools.
    let path = env::current_exe()
        .or_else(|e| {
            env::args_os()
                .next()
                .map(std::path::PathBuf::from)
                .filter(|p| p.components().count() > 1)
                .ok_or(e)
        })
        .map_err(|e| format!("cannot locate running xumi: {e}"))?;
    let bytes = fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(hex_digest(&bytes))
}

fn read_rows(path: &str) -> Result<Vec<Value>, String> {
    use std::io::BufRead;
    let file = fs::File::open(path).map_err(|e| format!("{path}: {e}"))?;
    let mut rows = vec![];
    for (i, line) in io::BufReader::new(file).lines().enumerate() {
        if i == LIMIT {
            return Err(format!("need 1..{LIMIT} samples or events"));
        }
        let row = line
            .map_err(|e| e.to_string())
            .and_then(|text| decode(&text))
            .map_err(|e| format!("{path}:{}: {e}", i + 1))?;
        rows.push(row);
    }
    Ok(rows)
}

pub(super) fn unsigned(value: &Value) -> Option<BigUint> {
    let number = value.as_number()?;
    number.as_str().parse().ok()
}

pub(super) fn number(value: &BigUint) -> Value {
    Value::Number(value.to_string().parse().expect("unsigned decimal"))
}

pub(super) fn mask(width: u64) -> BigUint {
    (BigUint::from(1u8) << width) - 1u8
}

fn check_expect(expected: &Value, outputs: &Value, events: bool) -> Result<(), String> {
    for (key, value) in expected.as_object().ok_or("expected output map")? {
        let width = outputs[key]["width"]
            .as_u64()
            .ok_or_else(|| format!("unexpected output field {key}"))?;
        if value.is_null() || unsigned(value).is_some_and(|n| n.bits() <= width) {
            continue;
        }
        if events && value.as_object().is_some_and(|m| m.len() == 2) {
            if let (Some(v), Some(k)) = (unsigned(&value["value"]), unsigned(&value["known"])) {
                if k.bits() <= width && &v & k == v {
                    continue;
                }
            }
        }
        return Err(format!("invalid {key}={value}"));
    }
    Ok(())
}

fn validate(rows: &[Value], spec: &Spec, outputs: &Value, events: bool) -> Result<(), String> {
    if !(1..=LIMIT).contains(&rows.len()) {
        return Err(format!("need 1..{LIMIT} samples or events"));
    }
    for (i, row) in rows.iter().enumerate() {
        let n = i + 1;
        if !row["inputs"].is_object() {
            return Err(format!("row {n}: expected inputs"));
        }
        for (key, value) in row.as_object().unwrap() {
            match key.as_str() {
                "inputs" => {}
                "before" if i == 0 || events && spec.observe.is_none() => {
                    return Err(format!("no before field at row {n}"))
                }
                "before" | "expect" => {
                    check_expect(value, outputs, events).map_err(|e| format!("row {n}: {e}"))?
                }
                "trigger" if spec.completion.is_some() && matches!(value.as_u64(), Some(0 | 1)) => {
                }
                "drain"
                    if spec.drain.is_some()
                        && value.as_object().is_some_and(|m| m.len() == 3)
                        && unsigned(&value["credit"]).is_some()
                        && unsigned(&value["debit"]).is_some()
                        && matches!(value["premise"].as_u64(), Some(0 | 1)) => {}
                _ => return Err(format!("row {n}: invalid or unexpected {key}")),
            }
        }
    }
    Ok(())
}

fn phase(row: &mut Value, bits: ObservedBits, outputs: &Value, name: &str, masks: &str) {
    let mut pins = Map::new();
    let mut partial = Map::new();
    for (key, value) in bits {
        let pin = if value.known.count_ones() == outputs[&key]["width"].as_u64().unwrap() {
            number(&value.value)
        } else {
            partial.insert(
                key.clone(),
                json!({"known":number(&value.known),"value":number(&value.value)}),
            );
            Value::Null
        };
        pins.insert(key, pin);
    }
    row[name] = Value::Object(pins);
    if !partial.is_empty() {
        row[masks] = Value::Object(partial);
    }
}

fn events(
    files: &Files,
    build: &Build,
    rows: &[Value],
    outputs: &Value,
    both: bool,
    engine: &str,
) -> Result<Vec<Value>, String> {
    let mut sim = build
        .simulation_plan()
        .and_then(|plan| {
            if engine == "orc" {
                vectors::orc_events(plan)
            } else {
                plan.event_interpreter()
            }
        })
        .map_err(|e| files.diagnostic(e))?;
    let mut trace = Vec::with_capacity(rows.len());
    for (i, request) in rows.iter().enumerate() {
        let index = i + 1;
        let inputs = request["inputs"]
            .as_object()
            .unwrap()
            .iter()
            .map(|(name, v)| {
                let n = unsigned(v).ok_or_else(|| format!("event {index}: invalid {name}={v}"))?;
                Ok((name.clone(), n))
            })
            .collect::<Result<Values, String>>()?;
        let mut row = json!({"event":index});
        let diagnostic = |e| format!("event {index}: {}", files.diagnostic(e));
        let after = if both {
            let (before, after) = sim.event_bits_phases(&inputs).map_err(diagnostic)?;
            phase(&mut row, before, outputs, "before", "before_partial");
            after
        } else {
            sim.event_bits(&inputs).map_err(diagnostic)?
        };
        phase(&mut row, after, outputs, "after", "partial");
        trace.push(row);
    }
    Ok(trace)
}

fn samples(
    files: &Files,
    build: &Build,
    rows: &[Value],
    engine: &str,
) -> Result<Vec<Value>, String> {
    use std::fmt::Write;
    let mut text = String::new();
    for row in rows {
        // Stream obligations take precedence over independent pin expectations.
        writeln!(&mut text, "{{\"inputs\":{}}}", row["inputs"]).unwrap();
    }
    let plan = build.simulation_plan().map_err(|e| files.diagnostic(e))?;
    let mut bytes = vec![];
    if engine == "orc" {
        let mut out = vectors::Trace::new(&mut bytes, NonZeroUsize::MIN);
        vectors::orc::<false>(plan, text.as_bytes(), &mut out, false)
    } else {
        vectors::planned_to(plan, false, &text, &mut bytes)
    }
    .map_err(|e| files.diagnostic(e))?;
    let mut trace = Vec::with_capacity(rows.len());
    for line in bytes.split(|&b| b == b'\n') {
        let row: Value = serde_json::from_slice(line).map_err(|e| e.to_string())?;
        if row == json!({"status":"ok","engine":engine,"samples":rows.len(),"checked":0}) {
            return Ok(trace);
        }
        if row["sample"] != trace.len() + 1 {
            return Err("invalid sample order".into());
        }
        trace.push(row);
    }
    Err("incomplete simulation".into())
}

fn prefix(path: &str, revision: &Value) -> Result<Value, String> {
    let mut raw = decode(&read_source(path)?)?;
    let saved = raw.get_mut("prefix").ok_or("invalid prefix format")?.take();
    if raw["format"] != FORMAT
        || raw["sha256"] != digest(&saved)
        || !saved["revision"].is_object()
        || !saved["requests"].is_array()
        || !matches!(saved["mode"].as_str(), Some("sim" | "events"))
        || !saved["stimulus"].is_string()
    {
        return Err("invalid prefix format or digest".into());
    }
    if saved["revision"] != *revision {
        let changed = [
            "compiler",
            "checker",
            "sources",
            "inventory",
            "signature",
            "arguments",
        ]
        .into_iter()
        .filter(|k| saved["revision"][k] != revision[k])
        .collect::<Vec<_>>();
        return Err(format!("stale snapshot: {}", changed.join(", ")));
    }
    Ok(saved)
}

pub(super) fn execute(opts: Options) -> Result<Value, String> {
    let files = Files {
        top: opts.arguments[0].clone(),
        libs: opts.design.libs,
        libraries: opts.design.libraries,
        library_roots: opts.design.library_roots,
        extensions: None,
        output: opts.capture.clone(),
        timing: Default::default(),
        images: Default::default(),
    };
    let (sources, selection, _) = files.load()?;
    let inventory = selection
        .inventory(&sources, "sources")
        .map_err(|e| files.diagnostic(e))?;
    let build = Project::default()
        .build_configured(
            &sources,
            &files.top,
            &opts.design.params,
            &[],
            &Default::default(),
            &selection.bindings,
        )
        .map_err(|e| files.diagnostic(e))?;
    let signature = build.signature();
    let compiler = executable()?;
    let mut hashes = json!({});
    for item in inventory["files"].as_array().unwrap() {
        hashes[item["path"].as_str().unwrap()] = item["sha256"].clone();
    }
    let revision = json!({"arguments":opts.arguments,"compiler":compiler,"checker":compiler,
        "sources":hashes,"inventory":digest(&inventory),"signature":digest(&signature)});
    let supplied = opts
        .timeline
        .map(|(mode, path)| read_rows(&path).map(|rows| (mode, rows)))
        .transpose()?;
    let saved = opts
        .replay
        .map(|path| prefix(&path, &revision))
        .transpose()?;
    let (mode, rows, spec) = if let Some(saved) = &saved {
        if let Some((mode, rows)) = supplied {
            if saved["mode"] != mode
                || saved["stimulus"] != digest(&rows)
                || !rows.starts_with(saved["requests"].as_array().unwrap())
            {
                return Err("stale stimulus".into());
            }
        }
        let spec = serde_json::from_value(saved["contract"].clone())
            .map_err(|e| format!("invalid prefix contract: {e}"))?;
        (
            saved["mode"].as_str().unwrap(),
            saved["requests"].as_array().unwrap().clone(),
            spec,
        )
    } else {
        let (mode, rows) = supplied.ok_or("missing timeline")?;
        (mode, rows, opts.spec)
    };
    let explicit = mode == "events";
    let engine = opts.engine.as_deref().unwrap_or("interpreter");
    let binding = monitor::bind(&signature, &spec, explicit)?;
    validate(&rows, &spec, &signature["outputs"], explicit)?;
    let trace = if explicit {
        events(
            &files,
            &build,
            &rows,
            &signature["outputs"],
            spec.observe.is_some(),
            engine,
        )?
    } else {
        samples(&files, &build, &rows, engine)?
    };
    if trace.len() != rows.len() {
        return Err("incomplete simulation".into());
    }
    let (current, selection_now, _) = files.load()?;
    if current != sources
        || selection_now.bindings != selection.bindings
        || executable()? != compiler
    {
        return Err("inputs changed during replay".into());
    }
    let result = monitor::inspect(&signature, &spec, &binding, explicit, &rows, &trace)?;
    let stop = result["bound"]["rows"].as_u64().unwrap() as usize;
    let stimulus = digest(&rows);
    let mut report = json!({"kind":"finite_trace","engine":engine,"mode":mode,"revision":revision,
        "contract":spec,"simulated":trace.len(),"stimulus":stimulus,"trace":digest(&trace)});
    if !result["first"].is_null() {
        let original = saved
            .as_ref()
            .map_or(stimulus.as_str(), |s| s["stimulus"].as_str().unwrap());
        let evidence = json!({"contract":spec,"revision":revision,"mode":mode,"result":result,
            "requests":&rows[..stop],"trace":&trace[..stop],"stimulus":original});
        if saved.as_ref().is_some_and(|s| *s != evidence) {
            return Err("first difference or prefix did not reproduce".into());
        }
        let checksum = digest(&evidence);
        report["prefix_sha256"] = json!(checksum);
        if let Some(path) = opts.capture {
            use io::Write;
            let mut out = fs::File::create_new(&path).map_err(|e| format!("{path}: {e}"))?;
            let bundle = json!({"format":FORMAT,"sha256":checksum,"prefix":evidence});
            writeln!(out, "{bundle}").map_err(|e| format!("{path}: {e}"))?;
        }
        if saved.is_some() {
            report["reproduced"] = json!(true);
        }
    } else if saved.is_some() {
        return Err("first difference or prefix did not reproduce".into());
    }
    report
        .as_object_mut()
        .unwrap()
        .extend(result.as_object().unwrap().clone());
    Ok(report)
}
