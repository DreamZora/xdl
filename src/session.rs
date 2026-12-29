//! JSONL requests share the checked project, never simulation state.
//! Each request supplies a complete override set and rereads every input.
pub(crate) mod images;
pub(crate) mod libraries;
pub(crate) mod v1;
use crate::Files;
use num_bigint::BigUint;
use serde::de::{self, Deserializer, MapAccess, Visitor};
use serde_json::{json, value::RawValue, Value};
use std::collections::BTreeMap;
use std::fmt;
use std::io::{self, BufRead, Write};
use std::process::ExitCode;
use xdl::project::Project;

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    #[serde(default, deserialize_with = "parameters")]
    params: BTreeMap<String, BigUint>,
    #[serde(default = "check")]
    emit: String,
    #[serde(default)]
    no_source_comments: bool,
}

fn identifier(name: &str) -> bool {
    let mut chars = name.chars();
    chars
        .next()
        .is_some_and(|c| c == '_' || c.is_ascii_alphabetic())
        && chars.all(|c| c == '_' || c.is_ascii_alphanumeric())
}

fn check() -> String {
    "check".into()
}

// Do not use a JSON map here. It silently overwrites duplicate parameters.
fn parameters<'de, D: Deserializer<'de>>(d: D) -> Result<BTreeMap<String, BigUint>, D::Error> {
    struct Params;
    impl<'de> Visitor<'de> for Params {
        type Value = BTreeMap<String, BigUint>;

        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("an object of unsigned integer parameters")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let mut params = BTreeMap::new();
            while let Some(key) = map.next_key::<String>()? {
                let raw = map.next_value::<&RawValue>()?.get();
                if !raw.bytes().all(|c| c.is_ascii_digit()) {
                    return Err(de::Error::custom(format!(
                        "expected unsigned integer for {key}"
                    )));
                }
                let value = raw.parse().map_err(de::Error::custom)?;
                if params.insert(key.clone(), value).is_some() {
                    return Err(de::Error::custom(format!("duplicate parameter {key}")));
                }
            }
            Ok(params)
        }
    }
    d.deserialize_map(Params)
}

fn request(project: &mut Project, files: &Files, line: &[u8]) -> Result<Value, String> {
    // Derived struct decoders also accept positional arrays.
    if line.iter().find(|c| !c.is_ascii_whitespace()) != Some(&b'{') {
        return Err("E_REQUEST: expected an object".into());
    }
    let req: Request = serde_json::from_slice(line).map_err(|e| format!("E_REQUEST: {e}"))?;
    let emit = req.emit.as_str();
    match emit {
        "sv" | "v" | "rtl" | "map" | "netmap" | "rtlil" | "gates" => (),
        "ir" | "signature" | "timing" | "check" if !req.no_source_comments => (),
        _ => {
            return Err(format!(
                "E_REQUEST: invalid emit or comment options for {emit}"
            ))
        }
    }
    let (build, _) = files.build(project, &req.params, std::iter::empty())?;
    let mut reply = json!({
        "ok": true, "top": build.top, "rebuilt": build.rebuilt, "reused": build.reused,
        "timing_rebound":build.timing_rebound
    });
    if emit != "check" {
        reply[emit] = Files::artifact(
            files.libs.is_empty(),
            &build,
            emit,
            !req.no_source_comments,
            false,
        )
        .map_err(|e| files.diagnostic(e))?;
    }
    if !build.notices().is_empty() {
        reply["notices"] = json!(build.notices());
    }
    Ok(reply)
}

pub fn run(files: &Files) -> io::Result<ExitCode> {
    let mut project = Project::default();
    let mut out = io::stdout().lock();
    let mut status = ExitCode::SUCCESS;
    for line in io::stdin().lock().split(b'\n') {
        let reply = match request(&mut project, files, &line?) {
            Ok(reply) => reply,
            Err(error) => {
                status = ExitCode::FAILURE;
                json!({"ok": false, "error": error})
            }
        };
        writeln!(out, "{reply}")?;
        out.flush()?;
    }
    Ok(status)
}
